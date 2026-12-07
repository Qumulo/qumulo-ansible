# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.seconds_since: the whole seconds a wait has run, from the timestamp the roles write when it starts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from ansible.errors import AnsibleFilterError
from ansible_collections.qumulo.cluster.plugins.filter import seconds_since as plugin
from ansible_collections.qumulo.cluster.plugins.filter.seconds_since import seconds_since

# datetime.UTC needs Python 3.11, and ansible-core 2.16 runs on Python 3.10 too.
UTC = timezone.utc  # noqa: UP017
STARTED = datetime(2026, 11, 20, 10, 0, 0, tzinfo=UTC)


@pytest.fixture
def now(monkeypatch):
    """now(seconds) sets the time now to that many seconds after STARTED."""

    def set_now(seconds):
        monkeypatch.setattr(plugin, "_now", lambda: STARTED + timedelta(seconds=seconds))

    return set_now


class TemplatedText(str):
    """Text as templating hands it to a filter: ansible-core 2.16 passes a variable's text as a str subclass."""


@pytest.mark.parametrize(
    ("started", "fmt"),
    [
        pytest.param("2026-11-20T10:00:00Z", None, id="the waits' default form, as now(utc=true, fmt='%Y-%m-%dT%H:%M:%SZ') writes it"),
        pytest.param("2026-11-20T10:00:00", "%Y-%m-%dT%H:%M:%S", id="the peer wait's form, without the Z"),
        pytest.param(TemplatedText("2026-11-20T10:00:00Z"), None, id="text a template hands over"),
        pytest.param("2026-11-20T11:00:00+0100", "%Y-%m-%dT%H:%M:%S%z", id="a timestamp with its own offset"),
    ],
)
def test_the_filter_gives_the_whole_seconds_from_the_timestamp_to_now(now, started, fmt):
    now(330.9)
    waited = seconds_since(started) if fmt is None else seconds_since(started, fmt)
    assert waited == 330
    assert isinstance(waited, int)
    assert not isinstance(waited, bool)


def test_the_earliest_of_several_timestamps_is_the_one_min_gives(now):
    # The restore's round reads its earliest wait as the min of the waits' timestamps, which compare as text.
    now(90)
    assert seconds_since(min(["2026-11-20T10:00:30Z", "2026-11-20T10:00:00Z", "2026-11-20T10:01:00Z"])) == 90


@pytest.mark.parametrize("elapsed", [0, 0.4, 299, 299.999, 300, 300.001, 301.5, -0.5, -1, -1.5])
@pytest.mark.parametrize("timeout", [0, 1, 300])
def test_a_wait_s_comparison_with_a_whole_number_of_seconds_holds_as_on_the_exact_time(now, elapsed, timeout):
    # The waits compare the seconds waited with a timeout that is a whole number, and divide a whole number less the
    # seconds waited by a whole delay and round up. Rounding down keeps both as they are on the exact time, a timestamp
    # a moment in the future included.
    now(elapsed)
    waited = seconds_since("2026-11-20T10:00:00Z")
    assert (waited >= timeout) is (elapsed >= timeout)
    assert -((waited - timeout) // 5) == -((elapsed - timeout) // 5)


@pytest.mark.parametrize(
    ("started", "fmt", "message"),
    [
        pytest.param(None, None, "seconds_since takes a timestamp as text, not None", id="null"),
        pytest.param(1795600800, None, "seconds_since takes a timestamp as text, not 1795600800", id="a number"),
        pytest.param(STARTED, None, "seconds_since takes a timestamp as text, not datetime", id="a datetime"),
        pytest.param("", None, "'' is not a timestamp in the format '%Y-%m-%dT%H:%M:%SZ'", id="empty"),
        pytest.param("2026-11-20 10:00:00", None, "'2026-11-20 10:00:00' is not a timestamp in the format '%Y-%m-%dT%H:%M:%SZ'", id="another form"),
        pytest.param("2026-11-20T10:00:00", None, "'2026-11-20T10:00:00' is not a timestamp in the format '%Y-%m-%dT%H:%M:%SZ'", id="no Z"),
        pytest.param(
            "2026-11-20T10:00:00Z",
            "%Y-%m-%dT%H:%M:%S",
            "'2026-11-20T10:00:00Z' is not a timestamp in the format '%Y-%m-%dT%H:%M:%S'",
            id="a Z the format lacks",
        ),
        pytest.param("2026-13-20T10:00:00Z", None, "'2026-13-20T10:00:00Z' is not a timestamp in the format '%Y-%m-%dT%H:%M:%SZ'", id="month 13"),
        pytest.param("2026-11-20T10:00:00Z", 5, "seconds_since takes its format as text, not 5", id="a format that is not text"),
    ],
)
def test_anything_but_a_timestamp_in_the_format_fails_naming_what_it_was_given(now, started, fmt, message):
    now(0)
    with pytest.raises(AnsibleFilterError) as error:
        seconds_since(started) if fmt is None else seconds_since(started, fmt)
    assert message in str(error.value)


@pytest.mark.parametrize(
    ("started", "fmt"),
    [
        pytest.param("2026-11-20T10:00:00 UTC", "%Y-%m-%dT%H:%M:%S %Z", id="UTC"),
        pytest.param("2026-11-20T02:00:00 PST", "%Y-%m-%dT%H:%M:%S %Z", id="another zone"),
        pytest.param("Z", "%Z", id="nothing else"),
    ],
)
def test_a_format_with_a_zone_name_fails_since_strptime_reads_the_name_without_its_offset(now, started, fmt):
    now(0)
    with pytest.raises(AnsibleFilterError) as error:
        seconds_since(started, fmt)
    assert str(error.value) == (
        f"seconds_since cannot read %Z in the format {fmt!r}: strptime reads a zone name without its offset, so give the offset with %z"
    )


def test_a_literal_percent_before_z_is_not_a_zone_name(now):
    now(330)
    assert seconds_since("2026-11-20T10:00:00%Z", "%Y-%m-%dT%H:%M:%S%%Z") == 330


@pytest.mark.parametrize(
    ("started", "fmt", "code"),
    [
        pytest.param("1795600800", "%s", "'s'", id="seconds since the epoch"),
        pytest.param("2026-11-20T10:00:00Z", "%Y-%m-%dT%H:%M:%SZ%Q", "'Q'", id="a code no Python reads"),
    ],
)
def test_a_code_strptime_does_not_read_fails_naming_the_format_and_the_code(now, started, fmt, code):
    # The reason after the format is Python's own text, whose wording may differ between Pythons; it names the code.
    now(0)
    with pytest.raises(AnsibleFilterError) as error:
        seconds_since(started, fmt)
    prefix = f"seconds_since: strptime does not read the format {fmt!r}: "
    assert str(error.value).startswith(prefix)
    assert code in str(error.value).removeprefix(prefix)


@pytest.mark.parametrize("started", ["2026-11-20", "2026-11-20 %"], ids=["without the percent", "with the percent"])
def test_a_format_that_ends_in_a_percent_fails_on_every_python(now, started):
    # Python 3.12.3 and 3.14's strptime refuse a stray % at the end of a format; Python 3.12.13 reads it as a % itself.
    now(0)
    with pytest.raises(AnsibleFilterError) as error:
        seconds_since(started, "%Y-%m-%d %")
    assert str(error.value) == "seconds_since: strptime does not read the format '%Y-%m-%d %': it ends in a % with no code after it"


@pytest.mark.parametrize(
    ("started", "fmt"),
    [("2026-11-20 10:00:00", "%Y-%m-%dT%H:%M:%SZ"), ("1795600800", "%s"), ("x", 5), (None, "%Y")],
    ids=["a timestamp in another form", "a code strptime does not read", "a format that is not text", "null"],
)
def test_each_failure_carries_its_whole_reason_in_its_own_text(now, started, fmt):
    # ansible-core 2.16 shows an error's own text alone, where later cores add its cause, so a failure with no cause
    # reads the same on every core.
    now(0)
    with pytest.raises(AnsibleFilterError) as error:
        seconds_since(started, fmt)
    assert error.value.__cause__ is None
    assert error.value.__context__ is None or error.value.__suppress_context__


def test_without_the_unit_tests_clock_the_filter_reads_the_time_now():
    started = (datetime.now(UTC) - timedelta(seconds=120)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert 119 <= seconds_since(started) <= 125


def test_the_plugin_offers_the_filter_by_its_name():
    assert plugin.FilterModule().filters() == {"seconds_since": seconds_since}
