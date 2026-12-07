# Copyright (c) 2026 Qumulo, Inc.
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""qumulo.cluster.seconds_since, which plugins/filter/seconds_since.yml documents."""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone

from ansible.errors import AnsibleFilterError

DEFAULT_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
# datetime.UTC needs Python 3.11, and ansible-core 2.16 runs on Python 3.10 too.
UTC = timezone.utc  # noqa: UP017
# What strptime says of a code it does not read, as opposed to a timestamp that does not match the format.
UNREAD_FORMAT = re.compile(r"is a bad directive in format")


def _now():
    """The time now, in UTC. The unit tests replace it."""
    return datetime.now(UTC)


def seconds_since(started, fmt=DEFAULT_FORMAT):
    """The whole seconds from started, a timestamp written in fmt and in UTC unless fmt gives an offset, to now. Rounded
    down, the seconds compared with >= or < against a whole number of seconds agree with the exact time."""
    if not isinstance(started, str):
        raise AnsibleFilterError(f"seconds_since takes a timestamp as text, not {started!r}")
    if not isinstance(fmt, str):
        raise AnsibleFilterError(f"seconds_since takes its format as text, not {fmt!r}")
    if "Z" in (directive[1] for directive in re.findall(r"%.", fmt)):
        raise AnsibleFilterError(
            f"seconds_since cannot read %Z in the format {fmt!r}: strptime reads a zone name without its offset, so give the offset with %z"
        )
    # Some Pythons' strptime refuse a % at the end of a format and others read it as a % itself, so it fails here on all.
    if re.sub(r"%.", "", fmt, flags=re.DOTALL).endswith("%"):
        raise AnsibleFilterError(f"seconds_since: strptime does not read the format {fmt!r}: it ends in a % with no code after it")
    # ansible-core 2.16 shows an error's own text alone and later cores add its cause, so no error here has a cause.
    try:
        moment = datetime.strptime(started, fmt)
    except ValueError as e:
        if UNREAD_FORMAT.search(str(e)):
            raise AnsibleFilterError(f"seconds_since: strptime does not read the format {fmt!r}: {e}") from None
        raise AnsibleFilterError(f"seconds_since: {started!r} is not a timestamp in the format {fmt!r}") from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return math.floor((_now() - moment).total_seconds())


class FilterModule:
    def filters(self):
        return {"seconds_since": seconds_since}
