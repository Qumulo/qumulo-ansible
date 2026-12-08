# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""The base of resources that wait for the server, or send more than one write in one task.

A wait owns its timing: it reads with no client retry, sleeps between reads until wait_timeout has passed, and treats
a read the cluster did not answer as one more poll. Waits keeps the record of what the task's writes have done, for
client.after_writes, so that a failure after them still reports changed, naming them.
"""

from __future__ import annotations

from ansible_collections.qumulo.cluster.plugins.module_utils.client import QumuloApiError, QumuloUnreachable, after_writes, answered
from ansible_collections.qumulo.cluster.plugins.module_utils.resource import Resource

POLL_INTERVAL = 5.0
UNANSWERED = object()  # a poll the cluster did not answer, as while a change briefly takes it away


class Waits:
    """The timing of one task's waits: a deadline, the polls, and the record of what the task's writes have done.

    restart() sets a new deadline, for a task that waits in phases, each with a wait_timeout of its own.
    """

    def __init__(self, client, timeout):
        self.client = client
        self.done = []  # what this task's writes have changed so far, for a request that fails after them
        self.unread = None  # the failure of the last poll that returned UNANSWERED, for a wait's timeout message
        self.misses = 0  # the polls that returned UNANSWERED, so that a wait can tell whether any read of a pass failed
        self.restart(timeout)

    def restart(self, timeout):
        self.timeout = timeout
        self.deadline = self.client.clock() + timeout
        self.last_failed = False  # whether the last poll since the restart returned UNANSWERED
        self.answered = False  # whether any poll since the restart was answered, for a timeout message that names a state

    def pause(self, interval=POLL_INTERVAL):
        """Sleep before the next poll, at most interval; False once the deadline has passed."""
        left = max(0.0, self.deadline - self.client.clock())
        if left <= 0:
            return False
        self.client.sleep(min(interval, left))
        return True

    def poll(self, route, **params):
        """One read for a wait: the record, None once it is gone, or UNANSWERED.

        The wait owns the timing, so the client does not retry the read.
        """
        try:
            found = self.client.get_or_none(route, params=params, retry_timeout=0)
        except QumuloUnreachable as e:
            return self.missed(e)
        except QumuloApiError as e:
            if e.status >= 500:
                return self.missed(e)
            raise
        self.read()
        return None if found is None else found.data

    def read(self):
        """Record a poll that was answered."""
        self.last_failed, self.answered = False, True

    def missed(self, error):
        """Record error as a poll's failure, one the wait polls past; UNANSWERED."""
        self.unread, self.last_failed = error, True
        self.misses += 1
        return UNANSWERED

    def unread_reason(self):
        """What a wait that read nothing saw, for its timeout message: the last failure it polled past, as not ready when
        the cluster answered and not answering when it did not."""
        if self.unread is None:
            return "not answering"
        return f"{'not ready' if answered(self.unread) else 'not answering'} ({self.unread})"

    def after_writes(self):
        """A request that fails after an earlier write of this task still leaves the cluster changed, by self.done."""
        return after_writes(self.done)


class PollingResource(Resource):
    """A Resource with a deadline from wait_timeout, the polls of a wait, and the record of what its writes have done."""

    def __init__(self, module, client):
        super().__init__(module, client)
        self.waits = Waits(client, self.params["wait_timeout"])

    @property
    def timeout(self):
        return self.waits.timeout

    @property
    def deadline(self):
        return self.waits.deadline

    @property
    def done(self):
        return self.waits.done

    def _pause(self):
        """Sleep before the next poll; False once wait_timeout has passed."""
        return self.waits.pause()

    def _poll(self, route, **params):
        return self.waits.poll(route, **params)

    def _after_writes(self):
        return self.waits.after_writes()
