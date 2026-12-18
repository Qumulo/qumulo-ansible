#!/usr/bin/python
# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

DOCUMENTATION = r"""
module: portal_hub
short_description: Accept a spoke's portal proposal on the hub, set its type and roots, or delete it
version_added: 0.1.0
author: Qumulo, Inc. (@Qumulo)
description:
  - Runs on the hub cluster. A spoke proposes a portal with M(qumulo.cluster.portal_spoke), which leaves a PENDING hub
    portal here; this module accepts it, authorizes its roots, and sets its type. The C(qumulo.cluster.portal_pair)
    role pairs both sides in one play.
  - The portal is identified by the pair of cluster UUIDs, this cluster's and O(spoke_cluster_uuid), and each root by its
    hub root path, never by a server id.
  - Accepting a portal or changing its type makes the hub and the spoke unavailable briefly; with O(wait), the module
    waits until the portal is ACCEPTED and settled, ACTIVE or for a suspended portal INACTIVE, with the O(type) and
    O(spoke_hosts) the task sets and each of O(authorized_roots) authorized, reading through the break.
  - Setting O(type=read_only), V(paused) or V(suspended) on a read-write portal drains the spoke. The portal reports
    QUIESCING, PAUSING or SUSPENDING until the spoke's outstanding writes reach the hub, and with O(wait), the module
    waits for that. O(type) says on which Qumulo Core releases the module makes each change.
  - With O(state=absent), deletes the hub portal. Deleting the spoke portal with M(qumulo.cluster.portal_spoke) removes
    the hub portal too; this module waits for that, or deletes the record of a spoke that no longer exists, for example
    after a rebuild gave the spoke a new UUID.
  - With O(state=present), the module fails when the hub portal is DELETING, and a real run fails when the spoke has
    proposed no portal. A cluster with more than one hub portal for O(spoke_cluster_uuid) fails, naming their ids.
options:
  spoke_cluster_uuid:
    description:
      - UUID of the spoke cluster. To remove the record of a rebuilt spoke, give the UUID it had before the rebuild.
    type: str
    required: true
  spoke_hosts:
    description:
      - IP addresses of the spoke cluster, as this cluster reaches them on the portal port.
      - Needed to accept the portal. Changed in place when they differ, compared in any order.
      - Never an FQDN. For a cluster with floating IPs, its floating IPs; for a multi-AZ cluster in AWS, its load
        balancer's IPs; otherwise its node IPs.
    type: list
    elements: dict
    suboptions:
      address:
        description: An IP address of the spoke.
        type: str
        required: true
      port:
        description: The spoke's portal port.
        type: int
        default: 3713
  type:
    description:
      - The portal's type. Unset keeps the type the spoke proposed or the hub last set. A task that names none authorizes
        roots or changes O(spoke_hosts) on a paused or suspended portal as on any other.
      - The module sets any of the four on an accepted portal by a hub PATCH, from any of the others. A change from
        V(paused) or V(suspended) to V(read_write) or V(read_only) takes effect at once.
      - Changing V(read_write) to V(read_only) drains the spoke first. The change needs Qumulo Core 7.10.3 or later, and
        so does accepting with V(read_only) a PENDING portal that the spoke proposed V(read_write); Qumulo Core 7.10.0.3
        answers either with HTTP 400. Below 7.10.3 the module refuses the change before any write, in check mode too. A
        portal whose type is already V(read_only) is not refused.
      - V(paused) and V(suspended) need Qumulo Core 7.11.0 or later. Below it the module refuses either before any write,
        in check mode too, whether or not the portal exists, with "type paused requires Qumulo Core 7.11.0 or later;
        <api_host> runs <version>". It decides by release; Qumulo Core 7.10.3 does not offer them.
        A spoke cannot create a portal of either type, so a PENDING portal is accepted and then set in the same run.
      - >-
        The module refuses to set V(paused) or V(suspended) on an accepted portal of another type that reads
        DISCONNECTED, before it sends the change. Each side reads a portal DISCONNECTED for a few seconds after a change
        of type settles, so with O(wait), and not in check mode, the module first waits while the portal reads
        DISCONNECTED, for 60 seconds at most. If it still does, or at once with O(wait=false) or in check mode, the
        module fails with "the hub portal for spoke <uuid> is still DISCONNECTED after <N>s, so the hub cannot reach the
        spoke: the hub takes a pause then, but the portal stays PAUSING and drains nothing until the spoke is back;
        restore the link and run again once both sides read the portal ACTIVE; if the spoke is gone for good, delete the
        portal instead (state=absent with allow_data_loss=true, or the edge_rebuild role)". The message says
        "DISCONNECTED" without "still ... after <N>s" when the module did not wait, and "a suspension" and "SUSPENDING"
        for V(suspended). A portal that already has the named type, a change of a settled portal to V(read_write) or
        V(read_only), and accepting a PENDING portal and setting its type in the same run are not refused. An
        O(wait_timeout) that runs out within the 60 seconds ends the wait with a timeout instead: "the hub portal for
        spoke <uuid> is ACCEPTED (status DISCONNECTED, type <type>) after <N>s; waited for a status other than
        DISCONNECTED before a pause; wait_timeout ran out within the 60s grace the module gives a spoke the hub cannot
        reach", with "before a suspension" for V(suspended), and C(changed) false. O(wait_timeout) counts from the start
        of the task, and the 60 seconds from the first DISCONNECTED read, or from the next read of DISCONNECTED after a
        poll that read nothing, so one of 60 or less always ends this way, or with "is not answering (...)" or "is not
        ready (...)" when its last poll read nothing. The wait can also end on a read of another client's change under
        way, PAUSING, SUSPENDING or QUIESCING. The module then treats that record as it treats one its first read shows:
        a pause or a suspension under way that reads DISCONNECTED gets the grace below and its refusal, a change to
        another type than the task names is waited out first, as the last paragraph of O(type) says, and when the
        portal then reads ACCEPTED and DISCONNECTED again, this wait runs again.
      - >-
        The module also refuses a pause or a suspension under way that the hub cannot finish, rather than wait
        O(wait_timeout) for a change that ends only once the link is back. The grace is 60 seconds, from a read of
        PAUSING or SUSPENDING and DISCONNECTED until a read that is ACTIVE or no longer PAUSING or SUSPENDING; a read of
        INACTIVE, or of any status but ACTIVE, does not end it. Before any write, a task that names a type is refused
        after the grace with O(wait), and at once in check mode or with O(wait=false); a task with O(state=present) that
        names no type is refused only when it waits and is not in check mode. With O(wait) the grace also runs in the
        wait for a change under way to end, before the task sends another type, in the wait after the task's own write,
        and in the wait for an unchanged portal to settle. In those a portal that has read DISCONNECTED, and not ACTIVE
        since, for 60 seconds is refused, with C(changed) true when the task had already written, as with its own PATCH
        to V(paused). In those waits, and in the two waits before any write that start on a DISCONNECTED read (the one
        above, and the one on a pause or a suspension under way), only polls that read the portal count: a poll that
        reads nothing, because the hub did not answer, or answered with a 5xx or not as Qumulo Core does, ends the
        grace, which starts again at the next read of DISCONNECTED, so a hub that restarts is not refused for the time
        it did not answer; the wait is still bounded by O(wait_timeout). Either of those two waits whose last poll read
        nothing when O(wait_timeout) ran out fails with "the hub portal for spoke <uuid> is not answering (<last
        failure>) after <N>s", or "is not ready (<last failure>) after <N>s" when that poll was answered, with a 5xx or
        not by Qumulo Core, with C(changed) false. The three waits with O(wait) above, for a change under way, after the
        task's own write and for an unchanged portal, share the one O(wait_timeout), so a wait whose deadline comes
        first, as when less than 60 seconds of it is left, ends with its own timeout failure instead: "is still PAUSING
        after <N>s; its type changes once it is ACCEPTED" for the wait for a change under way, and the one described at
        O(wait) for the others. Before any write, an O(wait_timeout) that runs out within the grace ends the wait for a
        pause or a suspension under way with a timeout too, not the refusal: "the hub portal for spoke <uuid> is PAUSING
        (status <status>, type <type>) after <N>s; waited for the pause under way to read ACTIVE or end; wait_timeout
        ran out within the 60s grace the module gives a spoke the hub cannot reach", with "the suspension" and
        SUSPENDING for a suspension, and C(changed) false, and without the last clause when no grace was running at the
        deadline. A spoke that is back within the grace is waited for. After the task's own accept, which a run that
        accepts a portal and pauses or suspends it does first, or its own change of O(spoke_hosts), which brings the
        link up as an accept does, the grace of each wait after a write starts only once the portal has read ACTIVE and
        then reads DISCONNECTED, and not ACTIVE since, again. Until that ACTIVE read the run waits, up to
        O(wait_timeout) if the link never comes up. The module fails with "the hub portal for spoke <uuid> is PAUSING
        and still DISCONNECTED after <N>s, so the hub cannot reach the spoke: the pause it took is pending, drains
        nothing until the spoke is back, and completes once the link returns; restore the link and run again once the
        change has completed; if the spoke is gone for good, delete the portal instead (state=absent with
        allow_data_loss=true, or the edge_rebuild role)". The message says "PAUSING and DISCONNECTED" without "still ...
        after <N>s" when the module did not wait, and when the last read is not DISCONNECTED "PAUSING and INACTIVE, and
        not ACTIVE since it read DISCONNECTED <N>s ago"; it says "SUSPENDING" and "the suspension" for a suspension.
      - >-
        The grace also covers a pause that finished during the task and whose spoke is lost: one the task sent, by a
        PATCH to V(paused), or one it read PAUSING, at its first read or in a wait, whatever type the task names. In
        the waits after a write and the wait for an unchanged portal to settle, a portal that reads ACCEPTED, paused and
        not ACTIVE after such a pause gets it: from a read of DISCONNECTED until a read that is ACTIVE or in another
        state, so a pause that read DISCONNECTED while PAUSING starts the 60 seconds afresh at its first ACCEPTED read of
        DISCONNECTED; a read of INACTIVE does not end it. A portal that already reads ACCEPTED and paused at the task's
        first read, which the task did not pause, gets no grace, whatever type the task names: it is waited for until
        O(wait_timeout), as a baseline run again while the edge reboots must. A recent O(pause_seen_at) gives it the
        grace, as that option says. After the task's own accept or change of O(spoke_hosts), this grace too starts only
        once the portal has read ACTIVE. After 60 seconds the task fails with "the hub portal for spoke <uuid> is
        ACCEPTED, paused and still DISCONNECTED after <N>s, so the hub cannot reach the spoke: the pause has drained the
        spoke into the hub, so a forced delete loses no spoke writes; restore the link and run again once both sides
        read the portal ACTIVE; if the spoke is gone for good, delete the portal instead (state=absent with
        allow_data_loss=true, or the edge_rebuild role)", with "ACCEPTED, paused and INACTIVE, and not ACTIVE since it
        read DISCONNECTED <N>s ago" in place of "ACCEPTED, paused and still DISCONNECTED after <N>s" when the last read
        is not DISCONNECTED, such as INACTIVE. The task has C(changed) true only when it wrote, and RV(drained) true.
        Without the refusal the wait would run to O(wait_timeout).
      - Both drain the spoke first, as a change to V(read_only) does, so the portal reads PAUSING or SUSPENDING until it
        settles ACCEPTED. With the link up, one that was read-write reads V(read_only) within seconds of the change;
        with the link already down when the change is sent, the hub reads it PAUSING or SUSPENDING with the type still
        V(read_write). A paused portal then reads ACCEPTED and ACTIVE on both sides. A suspended portal reads ACCEPTED
        and INACTIVE on both sides until its type is changed back, and its spoke's refusals say it "takes no part in
        portal quorum". Under the spoke root of either, listing or creating answers HTTP 403 C(fs_unavailable_error).
        Setting the type back resumes either.
      - A portal that is QUIESCING, PAUSING or SUSPENDING is a change under way. A task that names the type it is moving
        to (V(read_only) for QUIESCING, V(paused) for PAUSING, V(suspended) for SUSPENDING), or none, sends no type
        change and waits for the transition; a root it authorizes or an O(spoke_hosts) change it makes is still sent. A
        task that names another type waits, with O(wait) and before it reads the portal's roots, until the portal is no
        longer QUIESCING, PAUSING or SUSPENDING, then compares and sends its change; if O(wait_timeout) passes first it
        fails with "the hub portal for spoke <uuid> is still PAUSING after <N>s; its type changes once it is
        ACCEPTED", or, when its last poll read nothing, with "is not answering (<last failure>) after <N>s; its type
        changes once it is ACCEPTED", or "is not ready (<last failure>) ..." when that poll was answered, with a 5xx or
        not by Qumulo Core.
        With O(wait=false) it is refused before any write, saying to run with O(wait=true), or again once the portal is
        ACCEPTED. In check mode it reports the change without waiting. A PAUSING or SUSPENDING portal that the hub reads
        DISCONNECTED gets the refusal above instead, with O(wait=false) or in check mode.
    type: str
    choices: [read_write, read_only, paused, suspended]
  authorized_roots:
    description:
      - Hub root paths to authorize. Each must be a root the spoke proposed.
      - Roots not listed are left as they are, pending or authorized.
    type: list
    elements: str
    default: []
  state:
    description: Whether the hub portal exists.
    type: str
    choices: [present, absent]
    default: present
  allow_data_loss:
    description:
      - Allow deleting a hub portal whose spoke is DISCONNECTED, such as the record of a spoke that was rebuilt or
        destroyed. The delete is then forced, and spoke writes that the hub has not received are lost; a paused or
        suspended portal loses none, since the pause or the suspension drained the spoke into the hub.
      - A paused or suspended portal that does not read DISCONNECTED is deleted without O(allow_data_loss), as any reachable
        portal is.
      - Without it, deleting a DISCONNECTED hub portal fails before any request that changes the cluster.
      - A hub portal that is DELETING and DISCONNECTED, as it reads for a few seconds after its spoke's delete, is waited
        for first, with O(wait); only one that is still there after O(wait_timeout) fails.
      - Below Qumulo Core 7.10.3 the module takes a DEGRADED hub portal as it takes a DISCONNECTED one on any release;
        Qumulo Core 7.10.0.3 has no DISCONNECTED status and reads both a spoke it cannot reach and a reachable spoke in
        trouble DEGRADED. With O(allow_data_loss=true) the delete is forced (G-PORTAL-STALE). Without
        O(allow_data_loss), and with O(wait), the module first waits while the record reads DEGRADED, for a record that
        is not DELETING 60 seconds at most, or until O(wait_timeout) if that is shorter, and for a DELETING one until
        O(wait_timeout). If the record goes, nothing changes; if it reads a status the module takes as reachable, such
        as ACTIVE, it is deleted without force; if it still reads DEGRADED when the wait ends, the module fails before
        any change. Without O(wait), or in check mode, it fails at once. From 7.10.3 on, a DEGRADED hub portal is
        deleted without force.
      - Each side reads a pause or a suspension DISCONNECTED for a few seconds as it starts and as it settles. Without
        O(allow_data_loss), with O(wait) and not in check mode, the module waits while a portal that is paused or
        suspended reads DISCONNECTED, for 60 seconds at most (O(wait_timeout) if that is shorter, and up to
        O(wait_timeout) for a record that is DELETING, as the hub's record reads after the spoke's delete), and deletes
        it without force if it stops. If it still reads DISCONNECTED, the module fails before any change, saying that the
        spoke may be lost and how many seconds it waited, and that the pause or the suspension drained the spoke into
        the hub, so a forced delete loses no spoke writes. Without O(wait), or in check mode, it fails at once. The wait
        keys on the type the portal reads. A portal still PAUSING or SUSPENDING from read-write reads V(read_only)
        within seconds of the change while the link is up, and V(read_write) with it down, so one that reads
        DISCONNECTED is refused at once, as any DISCONNECTED portal is. A settled suspended hub record reads INACTIVE,
        not DISCONNECTED, whether or not its spoke is up, so it does not produce this message.
      - In each of those waits only polls that read the portal count toward the 60 seconds. A poll that reads nothing,
        because the cluster did not answer, or answered with a 5xx or not as Qumulo Core does, ends the grace, and the
        next read that is still DISCONNECTED, or DEGRADED below 7.10.3, starts it again; O(wait_timeout) still bounds
        the wait. A wait whose last poll read nothing when it ran out fails with "the hub portal for spoke <uuid> is not
        answering (<last failure>) after <N>s", or "is not ready (<last failure>) after <N>s" when that poll was
        answered, with a 5xx or not by Qumulo Core, with C(changed) false. C(docs/reference/troubleshooting.md) says
        what the parentheses hold.
    type: bool
    default: false
  wait:
    description:
      - After a change, wait until the portal is ACCEPTED and settled with the O(type) and O(spoke_hosts) the task sets
        and each of O(authorized_roots) authorized, or with O(state=absent) until it is gone. Other roots the spoke
        proposed may be pending or authorized.
      - Settled means ACTIVE, except for a suspended portal, which reads INACTIVE until its type is changed back and is
        settled at INACTIVE. PAUSING and SUSPENDING are transitions, waited for as QUIESCING is. A paused portal reads
        INACTIVE or DISCONNECTED for a few seconds on each side as the pause settles, so the module waits through those
        to ACTIVE, refusing one that stays DISCONNECTED for 60 seconds only as O(type) says.
      - A portal that needs no change but is still in a transition such as QUIESCING, PAUSING, or SUSPENDING from Qumulo
        Core 7.11.0 on, or not settled, such as a paused one that reads INACTIVE or DISCONNECTED, is waited for too,
        except a PAUSING or SUSPENDING one, or an ACCEPTED paused one that O(type) says gets the grace, that has read
        DISCONNECTED, and not ACTIVE since, for 60 seconds, which is refused. So a run during a drain returns once the
        drain is done. Its result then reports no change. A suspended portal that reads INACTIVE is settled at once.
      - When O(wait_timeout) passes, the failure gives the last read, then what the wait was for. First it names each of
        O(authorized_roots) that the last read did not show authorized, as "hub root /data authorized", and the declared
        O(spoke_hosts), when the last read differs from them, as "spoke_hosts 10.0.1.30:3713"; then its goal, "ACCEPTED
        and ACTIVE as paused", "ACCEPTED and INACTIVE as suspended", "ACCEPTED and ACTIVE as read_write", or, when the
        task names no O(type), "ACCEPTED and ACTIVE, or INACTIVE once suspended". With no root lacking and
        O(spoke_hosts) as declared, it names the goal alone. When the wait is one after a write, or the wait for an
        unchanged portal to settle, and its last read showed the portal ACCEPTED and V(paused) or V(suspended), such as
        a pause that finished before the task's first read and gets no grace, the failure returns RV(drained) true; a
        last read of PAUSING or SUSPENDING does not, and neither does the wait before a write. A wait whose last poll at
        O(wait_timeout) read nothing, because the cluster did not answer, or answered with a 5xx or not as Qumulo Core
        does, fails instead as "the hub portal for spoke <uuid> is not answering (<last failure>) after <N>s; waited
        for <goal>", or "is not ready (<last failure>) after <N>s; waited for <goal>" when that poll was answered, with
        a 5xx or not by Qumulo Core. It names the goal alone, not the state of an earlier read, and the wait after a
        write or for an unchanged portal still returns RV(drained) from its last answered read. The wait after a delete
        with O(state=absent) fails the same way, with C(changed) true and no "; waited for" ending.
      - >-
        In the wait after a write and the wait for an unchanged portal to settle, the path of a root that no read has
        shown yet, such as one another client proposed during the wait, is read as the wait reads the portal: once, with
        no client retry. A read that is not answered, is answered with a 5xx, or is answered not as Qumulo Core does,
        makes that whole poll one that read nothing: it ends the grace of the waits above, the path is read again at the
        next poll, and a wait that runs out so fails as not answering.
      - Before it pauses or suspends an accepted portal that reads DISCONNECTED, the module waits while it does, for 60
        seconds at most, and refuses if it still does; an O(wait_timeout) that runs out first, as one of 60 or less does
        while the grace is running, ends the wait with a timeout instead, as O(type) says. See O(type) for the refusal
        of a portal PAUSING or SUSPENDING that has read DISCONNECTED, and not ACTIVE since, for 60 seconds, in the
        waits.
      - >-
        With V(false), the module returns after its requests, and its result shows the portal as it was read just after
        them. That is one read, repeated until O(retry_timeout) with the client's backoff, and not a poll until
        O(wait_timeout). It waits through what a wait's poll does: no answer, a 5xx, and an answer not from Qumulo Core,
        since an accept or a change of type makes the hub briefly unavailable. A read that stays so until
        O(retry_timeout) fails with "the hub portal for spoke <uuid> is not answering (<last failure>) after <N>s", or
        "is not ready (<last failure>) after <N>s" when the last answer was a 5xx or not from Qumulo Core, with
        C(changed) true, and RV(maybe_applied) after a lost write. A portal that is gone fails with "is missing after
        the write". When a write's answer was lost, that read is compared with what the task declared, and the task
        fails with RV(maybe_applied), RV(expected) and RV(observed) when it does not show it;
        C(docs/explanation/state-management.md) says what counts. A write whose answer arrived is not compared, and
        neither is a lost accept or root authorization after which the module carried on to the writes after it, as the
        next paragraph says.
      - >-
        The module sends either the accept, which carries O(spoke_hosts) and every root to authorize, or one
        authorization for each root that is not yet authorized; then one PATCH of O(type), O(spoke_hosts) or both, which
        after an accept holds the type alone. When the answer of an accept or a root authorization is lost and writes
        are planned after it, the module reads the portal once, repeated until O(retry_timeout) through no answer, a 5xx
        and an answer not from Qumulo Core. When that read shows the write took, and the portal in the state the task
        planned the later writes for, the module notes "write reconciled after a lost connection", sends the later
        writes, and goes on as after any write. After an accept the read must show the portal ACCEPTED with each root
        the accept authorized among its authorized roots and the accept's O(spoke_hosts), since another client's accept
        reads ACCEPTED too. After a root authorization it must show the root among the authorized roots and the portal
        in the state the task read before its writes, and not ACCEPTED, DISCONNECTED and of another type for a task that
        names V(paused) or V(suspended), which the module refuses before any write. The PATCH after a carry-on leaves
        out each of O(type) and O(spoke_hosts) that the read already shows, and is not sent when none is left.
        Otherwise, when the read does not show the write, or the portal reads another state, such as one that another
        client set moving or is deleting, or is gone, the later writes are not sent, and the first answered read is
        compared with what the task declared at once, with O(wait=true) too, since waiting cannot bring a change that
        was never sent. A read that does not show it fails the task with C(changed) true, RV(maybe_applied),
        RV(expected) and RV(observed), and a message that ends "did not converge on <keys>; not sent after the lost
        write: <writes>; run the task again", where <writes> are "authorize hub root <path>" for each root still to
        authorize, then "set type", "set spoke_hosts" or "set spoke_hosts and type"; after a lost accept only "set type"
        can follow. A read that fails until O(retry_timeout) fails the task with C(changed) and RV(maybe_applied) true
        and a message that ends "reading back failed: <error>; not sent after the lost write: <writes>; run the task
        again", followed by "; this task had already <writes>" when earlier writes of the task took effect. A read that
        shows everything, as when another client made the change that was not sent, is waited on as after any write, and
        so is a lost write with nothing after it.
    type: bool
    default: true
  wait_timeout:
    description:
      - Seconds to wait, including for a delete that a portal transition blocks.
    type: int
    default: 600
  pause_seen_at:
    description:
      - The UTC time, in the form C(2026-12-08T10:00:00Z), taken from the controller's clock just before the
        C(qumulo.cluster.portal_pair) role's read that showed the portal PAUSING. The role passes it to the wait of a
        decommission whose read showed the portal PAUSING; this option is not for direct use.
      - >-
        The module measures its age once, at the start of the task, against the clock of the host it runs on. The 120
        seconds count from the given time to that start. A time between 0 and 120 seconds old, both included, makes the
        module treat the pause as one it read PAUSING itself, so a portal that reads ACCEPTED, paused and not ACTIVE
        gets the grace O(type) describes for a pause that finished during the task, and nothing else changes. A time
        older than 120 seconds, or later than the time now, is not trusted: the module waits as without the option, and
        gives this sentence, "pause_seen_at <time> is <age>s old, older than the 120s the module trusts, so the module
        gives a paused portal no grace for a spoke it cannot reach", or "pause_seen_at <time> is later than the time
        now, so the module gives a paused portal no grace for a spoke it cannot reach". A successful run returns the
        sentence in RV(notes). A failure raised once the module has measured the age, in its reads, writes and waits,
        ends its message with the sentence, after "; ", and keeps its other details, such as C(drained) and
        C(drained_type). A failure of a task that sent the pause itself, or read the portal PAUSING itself, does not
        carry the sentence, since the module gave the grace anyway, and neither does one of a task that read the portal
        SUSPENDING, since a suspension under way gets the grace too. Nor does a failure raised before the age is
        measured: one of the argument checks, the checks of the connection options, the check that each
        O(authorized_roots) path is absolute, or the refusal of a value that is not a time, below. The
        C(qumulo.cluster.portal_pair) role says when its wait starts too late.
      - >-
        A value that is not exactly such a time, with a real date, ASCII digits, no offset, no fraction and no space,
        fails the task before any request, with C(changed) false and "pause_seen_at '<value>' is not a UTC time in the
        form 2026-12-08T10:00:00Z". Check mode, O(wait=false) and O(state=absent) have no such wait, so the option
        changes nothing there but the note, or the ending of a failure's message, that an untrusted time adds, and a
        value that is not such a time is still refused.
    type: str
    version_added: 0.3.0
extends_documentation_fragment:
  - qumulo.cluster.connection
  - qumulo.cluster.attributes
  - qumulo.cluster.attributes.actiongroup_qumulo
attributes:
  check_mode:
    support: full
    details:
      - A proposal that an earlier task in check mode would make is predicted as accepted, with a note.
  diff_mode:
    support: full
  idempotent:
    support: partial
    details:
      - Accepting cannot be retried safely, so the module accepts only a PENDING portal (G-PORTAL-ONESHOT).
      - Hub portals carry no ETag, so a concurrent change between the read and a write goes undetected (G-PORTAL-ETAG).
      - The record of a spoke that no longer exists can only be forced away (G-PORTAL-STALE).
notes:
  - "API: GET /v2/portal/hubs/, GET, PATCH and DELETE /v2/portal/hubs/{id}, POST /v2/portal/hubs/{id}/accept,
    POST /v2/portal/hubs/{id}/roots/{dir}, GET /v1/files/{ref}/info/attributes."
  - Idempotency gaps G-PORTAL-ONESHOT, G-PORTAL-ETAG and G-PORTAL-STALE apply.
  - Refusals that come before any write, in check mode too, are the release gate for V(paused) and V(suspended), the
    change to V(read_only) below Qumulo Core 7.10.3, and a pause or a suspension of a portal that reads DISCONNECTED
    (see O(type)).
  - A PATCH that repeats the stored value still rewrites the record and re-runs its connectivity checks (QUIRK-005), so
    the module sends O(type) and O(spoke_hosts) only when they differ.
"""

EXAMPLES = r"""
# These tasks carry no connection options. Each takes them from the play host's qumulo_* variables or, under a
# module_defaults header for group/qumulo.cluster.qumulo that gives api_host, from that header; for a host with none of
# the variables, from the QUMULO_* environment variables.
- name: Accept the edge's portal and authorize its root
  qumulo.cluster.portal_hub:
    spoke_cluster_uuid: "{{ hostvars['edge01'].qumulo_cluster_uuid }}"
    spoke_hosts:
      - address: 10.0.1.20
    authorized_roots: [/data]

- name: Reach the edge at its new address
  qumulo.cluster.portal_hub:
    spoke_cluster_uuid: "{{ hostvars['edge01'].qumulo_cluster_uuid }}"
    spoke_hosts:
      - address: 10.0.1.21

- name: Preview accepting the second edge's portal
  qumulo.cluster.portal_hub:
    spoke_cluster_uuid: "{{ hostvars['edge02'].qumulo_cluster_uuid }}"
    spoke_hosts:
      - address: 10.0.2.20
    authorized_roots: [/data]
  check_mode: true
  diff: true
  register: edge02_preview

- name: Show the predicted portal and what the module noted
  ansible.builtin.debug:
    msg: >-
      {{ edge02_preview.portal.state | default('not proposed yet') }},
      notes: {{ edge02_preview.notes | default([]) }}

- name: Authorize a second root the edge has proposed
  # Roots not listed are left as they are, so the first root stays authorized.
  qumulo.cluster.portal_hub:
    spoke_cluster_uuid: "{{ hostvars['edge01'].qumulo_cluster_uuid }}"
    authorized_roots: [/archive]

- name: Accept the edge's portal and return before it is ACTIVE
  qumulo.cluster.portal_hub:
    spoke_cluster_uuid: "{{ hostvars['edge01'].qumulo_cluster_uuid }}"
    spoke_hosts:
      - address: 10.0.1.20
    authorized_roots: [/data]
    wait: false

- name: Drain the edge before deleting its portal
  # The portal reads QUIESCING until the edge's outstanding writes reach the hub; the module waits for that, so the
  # delete that follows strands no writes. On a hub below Qumulo Core 7.10.3 this task fails before any write.
  qumulo.cluster.portal_hub:
    spoke_cluster_uuid: "{{ hostvars['edge01'].qumulo_cluster_uuid }}"
    type: read_only

- name: Delete the drained portal
  # Deleting the spoke's portal with qumulo.cluster.portal_spoke removes this one too; the module waits for that.
  qumulo.cluster.portal_hub:
    spoke_cluster_uuid: "{{ hostvars['edge01'].qumulo_cluster_uuid }}"
    state: absent

- name: Make the second edge's portal read-write, which makes both clusters unavailable briefly
  qumulo.cluster.portal_hub:
    spoke_cluster_uuid: "{{ hostvars['edge02'].qumulo_cluster_uuid }}"
    type: read_write

- name: Pause the second edge's portal
  # Needs Qumulo Core 7.11.0 or later; below it the task fails before any write, in check mode too. The change drains
  # the edge into the hub, and the module waits until the portal is ACCEPTED and ACTIVE as paused. A paused portal
  # reads ACCEPTED and ACTIVE on both sides, with client access to the edge's spoke root off. A second run
  # changes nothing. A task with type read_write resumes it at once.
  qumulo.cluster.portal_hub:
    spoke_cluster_uuid: "{{ hostvars['edge02'].qumulo_cluster_uuid }}"
    type: paused

- name: Suspend the second edge's portal
  # Unlike a paused portal, a suspended one reads ACCEPTED and INACTIVE on both sides until the type is changed back,
  # and the edge's refusals say it "takes no part in portal quorum". The module waits until the portal is ACCEPTED and
  # INACTIVE as suspended.
  qumulo.cluster.portal_hub:
    spoke_cluster_uuid: "{{ hostvars['edge02'].qumulo_cluster_uuid }}"
    type: suspended

- name: Remove the record of the edge as it was before a rebuild
  # Check that the old edge is gone first: below Qumulo Core 7.10.3 the collection takes DEGRADED as an edge the hub
  # cannot reach, and Qumulo Core 7.10.0.3 reads an edge that is up and in trouble DEGRADED too.
  # Forced: writes the hub had not received from the old edge are lost. After a rebuild, the last entry of the edge's
  # qumulo_previous_cluster_uuids is the UUID it had before.
  qumulo.cluster.portal_hub:
    spoke_cluster_uuid: "{{ hostvars['edge01'].qumulo_previous_cluster_uuids | last }}"
    state: absent
    allow_data_loss: true
"""

RETURN = r"""
portal:
  description:
    - The hub portal after the task, empty after a delete. M(qumulo.cluster.portal_info) reports hubs and spokes in this shape.
    - In check mode, a portal that is not proposed yet holds only the options.
  returned: always
  type: dict
  contains:
    hub_cluster_uuid:
      description: UUID of this cluster.
      type: str
    spoke_cluster_uuid:
      description: UUID of the spoke cluster.
      type: str
    hub_hosts:
      description: Always V(null) on a hub, which does not record where the spoke reaches it.
      type: list
      elements: dict
    spoke_hosts:
      description: Where this cluster reaches the spoke, each with C(address) and C(port).
      type: list
      elements: dict
    type:
      description: >-
        V(read_write), V(read_only), V(paused) or V(suspended). The last two need Qumulo Core 7.11.0 or later.
      type: str
    state:
      description: >-
        V(PENDING), V(ACCEPTED), or a transition state: V(QUIESCING), V(PAUSING), V(DELETING), and from Qumulo Core 7.11.0
        on V(SUSPENDING). The API of Qumulo Core 7.10.0.3 documents neither V(QUIESCING) nor V(PAUSING).
      type: str
    status:
      description: >-
        V(ACTIVE), V(INACTIVE), V(DEGRADED) or V(DISCONNECTED). The API of Qumulo Core 7.10.0.3 does not document
        V(DISCONNECTED), and its hub reads a spoke it cannot reach V(DEGRADED), as it reads a reachable spoke in trouble.
      type: str
    roots:
      description: Each root with C(spoke_root), always V(null) on a hub, C(hub_root) and C(authorized).
      type: list
      elements: dict
  sample:
    hub_cluster_uuid: 4b3c802f-8201-42b7-bb41-28f562cd8dfd
    spoke_cluster_uuid: 625d63a2-9663-4b0e-9d45-ec119a5a9a49
    hub_hosts: null
    spoke_hosts: [{address: 10.0.1.20, port: 3713}]
    type: read_write
    state: ACCEPTED
    status: ACTIVE
    roots: [{spoke_root: null, hub_root: /data, authorized: true}]
notes:
  description: What the module noticed, such as a proposal that check mode could not see yet.
  returned: when there is something to note
  type: list
  elements: str
  sample: [spoke 625d63a2-9663-4b0e-9d45-ec119a5a9a49 has proposed no portal to this hub yet; qumulo.cluster.portal_spoke on the spoke proposes it]
maybe_applied:
  description: True when a write's answer was lost, by a lost connection or a gateway's HTTP 502 or 504, and reading the portal back did not confirm
    that it took effect, or failed.
  returned: on such a failure
  type: bool
  sample: true
expected:
  description: >-
    The values the read had to show, for the keys that it did not show, among C(roots), C(spoke_hosts), C(state) and
    C(type), in the shape of RV(portal).
  returned: on a failure when the first answered read after a write whose answer was lost, other than a lost accept
    or root authorization that the module carried on after, did not show what the task declared, beside
    RV(maybe_applied); with O(wait=true) only when the lost write stopped writes planned after it
  type: dict
  sample: {spoke_hosts: [{address: 10.0.1.30, port: 3713}]}
observed:
  description: >-
    What the cluster read back for the keys of RV(expected), and also C(state) when C(type) differs on a portal that is
    QUIESCING, PAUSING or SUSPENDING.
  returned: on a failure when the first answered read after a write whose answer was lost, other than a lost accept
    or root authorization that the module carried on after, did not show what the task declared, beside
    RV(maybe_applied); with O(wait=true) only when the lost write stopped writes planned after it
  type: dict
  sample: {spoke_hosts: [{address: 10.0.0.20, port: 3713}]}
drained:
  description: >-
    True when a wait after a write, or the wait for an unchanged portal to settle, fails while its last answered read
    showed the hub portal ACCEPTED and V(paused) or V(suspended): the refusal of a finished pause whose spoke is lost,
    and the O(wait_timeout) failure of those waits, including one that ends not answering. The pause or the suspension
    drained the spoke into the hub before it settled, so the spoke's writes are on the hub. It reports what the hub last
    read, not what the task asked for, so a task that tried to set V(read_write) on a paused portal whose spoke is lost
    gets it too. It is never returned when the last answered read was PAUSING or SUSPENDING, which has not finished
    draining. The C(portal_pair) role reads it with RV(drained_type), and takes such a failure as a settled pause or
    suspension.
  returned: on the failure of a wait after a write, or of the wait for an unchanged portal to settle, whose last
    answered read showed the portal ACCEPTED and paused or suspended
  type: bool
  sample: true
drained_type:
  description: >-
    The type of the last read that RV(drained) reports, V(paused) or V(suspended), so a caller need not infer it from
    the state of the change under way.
  returned: with RV(drained)
  type: str
  sample: paused
"""

from ansible_collections.qumulo.cluster.plugins.module_utils.common import qumulo_module, run_resource
from ansible_collections.qumulo.cluster.plugins.module_utils.portal import PortalHub

HOST = {"address": {"type": "str", "required": True}, "port": {"type": "int", "default": 3713}}
ARGUMENT_SPEC = {
    "spoke_cluster_uuid": {"type": "str", "required": True},
    "spoke_hosts": {"type": "list", "elements": "dict", "options": HOST},
    "type": {"type": "str", "choices": ["read_write", "read_only", "paused", "suspended"]},
    "authorized_roots": {"type": "list", "elements": "str", "default": []},
    "state": {"type": "str", "choices": ["present", "absent"], "default": "present"},
    "allow_data_loss": {"type": "bool", "default": False},
    "wait": {"type": "bool", "default": True},
    "wait_timeout": {"type": "int", "default": 600},
    "pause_seen_at": {"type": "str"},
}


def main():
    run_resource(qumulo_module(ARGUMENT_SPEC), PortalHub)


if __name__ == "__main__":
    main()
