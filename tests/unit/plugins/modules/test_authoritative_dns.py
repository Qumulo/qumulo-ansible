# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.authoritative_dns, driven through FakeQumulo. Response bodies follow the public qumulo-api SDK."""

from __future__ import annotations

import pytest
from ansible_collections.qumulo.cluster.plugins.modules import authoritative_dns
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID, NO_HEADER

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
SETTINGS = "/v1/authoritative-dns/settings"
NAME = "edge01.corp.example.com."


def stored(enabled=True, fqdn=NAME, host_restrictions=(), record_ttl_seconds=0):
    return {"enabled": enabled, "fqdn": fqdn, "host_restrictions": list(host_restrictions), "record_ttl_seconds": record_ttl_seconds}


def writes(fake):
    return [e for e in fake.log if e.method != "GET" and not e.background]


def openapi(*fields):
    """The part of /openapi.json the record_ttl_seconds gate reads: the settings PATCH, which lists the TTL from 7.10.3."""
    body = {"type": "object", "properties": {name: {"type": "number"} for name in ("enabled", "fqdn", "host_restrictions", *fields)}}
    return {"paths": {SETTINGS: {"patch": {"requestBody": {"content": {"application/json": {"schema": body}}}}}}}


@pytest.fixture(autouse=True)
def cache_home(monkeypatch, tmp_path):
    """Where the record_ttl_seconds gate caches what it read of /openapi.json."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))


def test_matching_is_unchanged_and_sends_no_write(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(host_restrictions=["10.0.0.0-10.255.255.255"]), etag='"AQAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "enabled": True, "fqdn": NAME, "host_restrictions": ["10.0.0.0/8"], "record_ttl_seconds": 0})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["authoritative_dns"] == {"enabled": True, "fqdn": NAME, "host_restrictions": ["10.0.0.0-10.255.255.255"], "record_ttl_seconds": 0}
    assert writes(fake) == []


def test_a_name_without_its_final_dot_is_the_stored_name(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(), etag='"AQAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "fqdn": "edge01.corp.example.com"})

    assert result["changed"] is False, result.get("msg")


def test_change_patches_only_the_changed_keys_and_the_name_with_its_dot(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(enabled=False, fqdn=""), etag='"AQAAAA"')
    fake.expect("PATCH", SETTINGS, body={"enabled": True, "fqdn": NAME}, if_match=NO_HEADER, response=stored())
    fake.expect("GET", SETTINGS, response=stored(), etag='"AgAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "enabled": True, "fqdn": "edge01.corp.example.com"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["authoritative_dns"] == stored()


@pytest.mark.parametrize("version", ["7.10.0.3", "7.10.3", "7.11.1", "7.11.1.1", "7.11.1A"])
def test_before_7_11_2_the_write_carries_no_if_match(fake_api, run_module, version):
    """QUIRK-024: from 7.10.3 to 7.11.1, once the settings were written, the GET ETag never matches what PATCH checks, so a
    PATCH sending it fails 412. The release 7.10.0.3 takes it, but the module sends it only from 7.11.2."""
    fake = fake_api(version=version)
    fake.expect("GET", SETTINGS, response=stored(), etag='"CdDVaw"')
    fake.expect("PATCH", SETTINGS, body={"host_restrictions": ["192.0.2.9"]}, if_match=NO_HEADER)
    fake.expect("GET", SETTINGS, response=stored(host_restrictions=["192.0.2.9"]), etag='"other"')

    result = run_module(authoritative_dns, {**CONNECTION, "host_restrictions": ["192.0.2.9"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


@pytest.mark.parametrize("version", ["7.11.2", "7.11.2.1", "7.11.2A", "7.12.0"])
def test_from_7_11_2_the_write_carries_the_etag_of_the_read(fake_api, run_module, version):
    fake = fake_api(version=version)
    fake.expect("GET", SETTINGS, response=stored(), etag='"CdDVaw"')
    fake.expect("PATCH", SETTINGS, body={"host_restrictions": ["192.0.2.9"]}, if_match='"CdDVaw"')
    fake.expect("GET", SETTINGS, response=stored(host_restrictions=["192.0.2.9"]), etag='"other"')

    result = run_module(authoritative_dns, {**CONNECTION, "host_restrictions": ["192.0.2.9"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


STALE_ETAG = {"error_class": "db_revision_mismatch_error", "description": "the settings changed"}


def test_from_7_11_2_a_write_refused_412_is_built_again_on_a_reread(fake_api, run_module):
    """Another client set the time to live between the read and the write; the retry keeps it and carries the re-read's ETag."""
    raced = stored(record_ttl_seconds=60)
    fake = fake_api(version="7.11.2")
    fake.expect("GET", SETTINGS, response=stored(), etag='"1"')
    fake.expect("PATCH", SETTINGS, body={"host_restrictions": ["192.0.2.9"]}, if_match='"1"', status=412, response=STALE_ETAG)
    fake.expect("GET", SETTINGS, response=raced, etag='"2"')
    fake.expect("PATCH", SETTINGS, body={"host_restrictions": ["192.0.2.9"]}, if_match='"2"')
    fake.expect("GET", SETTINGS, response=stored(host_restrictions=["192.0.2.9"], record_ttl_seconds=60), etag='"3"')

    result = run_module(authoritative_dns, {**CONNECTION, "host_restrictions": ["192.0.2.9"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["authoritative_dns"] == stored(host_restrictions=["192.0.2.9"], record_ttl_seconds=60)


def test_from_7_11_2_a_reread_after_412_that_already_holds_the_change_writes_nothing(fake_api, run_module):
    fake = fake_api(version="7.11.2")
    fake.expect("GET", SETTINGS, response=stored(), etag='"1"')
    fake.expect("PATCH", SETTINGS, body={"host_restrictions": ["192.0.2.9"]}, if_match='"1"', status=412, response=STALE_ETAG)
    fake.expect("GET", SETTINGS, response=stored(host_restrictions=["192.0.2.9"]), etag='"2"')
    fake.expect("GET", SETTINGS, response=stored(host_restrictions=["192.0.2.9"]), etag='"2"')

    result = run_module(authoritative_dns, {**CONNECTION, "host_restrictions": ["192.0.2.9"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False


def test_from_7_11_2_a_write_refused_412_three_times_fails_with_the_412(fake_api, run_module):
    fake = fake_api(version="7.11.2")
    for n in range(1, 4):
        fake.expect("GET", SETTINGS, response=stored(record_ttl_seconds=n), etag=f'"{n}"')
        fake.expect("PATCH", SETTINGS, body={"host_restrictions": ["192.0.2.9"]}, if_match=f'"{n}"', status=412, response=STALE_ETAG)

    result = run_module(authoritative_dns, {**CONNECTION, "host_restrictions": ["192.0.2.9"]})

    assert result["failed"] is True
    assert result["msg"] == (
        "PATCH /v1/authoritative-dns/settings failed: HTTP 412 db_revision_mismatch_error: the settings changed "
        "(the resource changed between read and write; re-run the task)"
    )
    assert result["status"] == 412
    assert not result.get("changed")


def test_from_7_11_2_check_mode_sends_no_write(fake_api, run_module):
    fake = fake_api(version="7.11.2")
    fake.expect("GET", SETTINGS, response=stored(), etag='"1"')

    result = run_module(authoritative_dns, {**CONNECTION, "host_restrictions": ["192.0.2.9"]}, check_mode=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert writes(fake) == []


def test_host_restrictions_are_compared_as_sets_of_addresses(fake_api, run_module):
    """The cluster merges, sorts and rewrites the ranges: 10.0.0.0/30 and 10.0.0.5 come back as 10.0.0.0-3 and 10.0.0.5."""
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(host_restrictions=["10.0.0.0-3", "10.0.0.5", "2001:db8::-ff"]), etag='"AQAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "host_restrictions": ["2001:DB8::/120", "10.0.0.5", "10.0.0.2-10.0.0.3", "10.0.0.0/31"]})

    assert result["changed"] is False, result.get("diff") or result.get("msg")
    assert result["authoritative_dns"]["host_restrictions"] == ["10.0.0.0-10.0.0.3", "10.0.0.5", "2001:db8::-2001:db8::ff"]


def test_host_restrictions_are_sent_as_a_list(fake_api, run_module):
    """QUIRK-023: the API documentation types host_restrictions as a string, but the cluster takes and returns a list."""
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(), etag='"AQAAAA"')
    fake.expect("PATCH", SETTINGS, body={"host_restrictions": ["10.0.0.0-10.0.0.3", "192.168.10.7"]}, if_match=NO_HEADER)
    fake.expect("GET", SETTINGS, response=stored(host_restrictions=["10.0.0.0-3", "192.168.10.7"]), etag='"AgAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "host_restrictions": ["192.168.10.7", "10.0.0.0/30"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["authoritative_dns"]["host_restrictions"] == ["10.0.0.0-10.0.0.3", "192.168.10.7"]


def test_an_ipv4_mapped_address_is_its_ipv4_address(fake_api, run_module):
    """The cluster stores ::ffff:192.0.2.7 as 192.0.2.7, so the module compares it so too."""
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(host_restrictions=["192.0.2.7"]), etag='"AQAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "host_restrictions": ["::ffff:192.0.2.7"]})

    assert result["changed"] is False, result.get("diff") or result.get("msg")


def test_an_empty_list_lets_every_client_query(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(host_restrictions=["10.0.0.0-255"]), etag='"AQAAAA"')
    fake.expect("PATCH", SETTINGS, body={"host_restrictions": []}, if_match=NO_HEADER)
    fake.expect("GET", SETTINGS, response=stored(), etag='"AgAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "host_restrictions": []})

    assert result["changed"] is True, result.get("msg")
    assert result["authoritative_dns"]["host_restrictions"] == []


def test_check_mode_reports_changed_and_sends_no_write(fake_api, run_module):
    fake = fake_api()
    fake.serve("/openapi.json", openapi("record_ttl_seconds"))
    fake.expect("GET", SETTINGS, response=stored(), etag='"AQAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "record_ttl_seconds": 60}, check_mode=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["authoritative_dns"]["record_ttl_seconds"] == 60
    assert writes(fake) == []


def test_diff_returns_before_and_after(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(enabled=False), etag='"AQAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "enabled": True}, check_mode=True, diff=True)

    assert result["diff"] == {"before": stored(enabled=False), "after": stored()}


def test_a_read_answered_503_while_out_of_quorum_is_retried(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", SETTINGS, status=503, response={"error_class": "configs_are_empty", "description": "configurations have not been loaded yet"})
    fake.expect("GET", SETTINGS, response=stored(), etag='"AQAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "enabled": True})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False


def test_an_empty_name_fails_before_the_write_on_a_cluster_that_has_one(fake_api, run_module):
    """G-DNS-FQDN-CLEAR: once a name is set, the cluster refuses to clear it."""
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(), etag='"AQAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "fqdn": ""})

    assert result["failed"] is True
    assert f'fqdn: "" asks to clear the name {NAME}' in result["msg"]
    assert "leave fqdn out, or declare that name" in result["msg"]
    assert "list dns.fqdn in qumulo_terraform_owned_areas" in result["msg"]
    assert "enabled" not in result["msg"]
    assert writes(fake) == []


def test_an_empty_name_on_a_cluster_never_named_changes_nothing(fake_api, run_module):
    """What a read of a cluster that has never had a name returns can be given back, as capture and network_info do."""
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(enabled=False, fqdn=""), etag='"AQAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "enabled": False, "fqdn": "", "host_restrictions": [], "record_ttl_seconds": 0})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == []


@pytest.mark.parametrize(
    "fqdn", ["edge..example.com", ".", "edge example.com", "-edge.example.com", "edge-.example.com", "a" * 64 + ".example.com", "edge.example.com\n"]
)
def test_a_name_that_is_not_a_dns_name_fails_before_any_request(fake_api, run_module, fqdn):
    fake = fake_api()

    result = run_module(authoritative_dns, {**CONNECTION, "fqdn": fqdn})

    assert result["failed"] is True
    assert f"fqdn: '{fqdn}' is not a DNS name" in result["msg"]
    assert fake.log == []


LABEL_OF_63 = "a" * 63
# Three labels of 63 and one of 48, with the dots between them and the final dot: 241 characters, the longest name
# Qumulo Core 7.11.2 takes.
NAME_OF_241 = f"{LABEL_OF_63}.{LABEL_OF_63}.{LABEL_OF_63}.{'b' * 48}."
NAME_OF_242 = f"{LABEL_OF_63}.{LABEL_OF_63}.{LABEL_OF_63}.{'b' * 49}."
# The longest name a release before 7.11.2 stores: 255 characters with its final dot.
NAME_OF_255 = f"{LABEL_OF_63}.{LABEL_OF_63}.{LABEL_OF_63}.{'b' * 62}."


@pytest.mark.parametrize("fqdn", [NAME_OF_241, NAME_OF_241.removesuffix(".")], ids=["with_final_dot", "without_final_dot"])
def test_a_name_of_241_characters_with_its_final_dot_is_written(fake_api, run_module, fqdn):
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(), etag='"AQAAAA"')
    fake.expect("PATCH", SETTINGS, body={"fqdn": NAME_OF_241})
    fake.expect("GET", SETTINGS, response=stored(fqdn=NAME_OF_241), etag='"AgAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "fqdn": fqdn})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["authoritative_dns"]["fqdn"] == NAME_OF_241


@pytest.mark.parametrize("check_mode", [False, True], ids=["apply", "check_mode"])
@pytest.mark.parametrize(
    "fqdn",
    [NAME_OF_242, NAME_OF_242.removesuffix("."), "a." * 127 + "ab"],
    ids=["242_with_final_dot", "241_without_final_dot", "257_with_final_dot"],
)
def test_a_name_over_241_characters_with_its_final_dot_fails_before_any_request(fake_api, run_module, fqdn, check_mode):
    """On every release, 7.10.0.3 included, which stores a name of up to 255 characters with its final dot."""
    fake = fake_api(version="7.10.0.3")

    result = run_module(authoritative_dns, {**CONNECTION, "enabled": True, "fqdn": fqdn}, check_mode=check_mode)

    assert result["failed"] is True
    size = len(fqdn.removesuffix(".")) + 1
    assert result["msg"] == (
        f"fqdn: '{fqdn}' is {size} characters with its final dot, over the limit of 241: the cluster answers for names "
        "under it as long as ns4294967295.<fqdn>, which must fit in a DNS name's 255 bytes"
    )
    assert fake.log == []


@pytest.mark.parametrize("check_mode", [False, True], ids=["apply", "check_mode"])
def test_a_longer_name_the_cluster_already_holds_is_read_and_can_be_turned_off(fake_api, run_module, check_mode):
    """A release before 7.11.2 stores a name of up to 255 characters with its final dot; only a name the task declares is
    held to 241."""
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(fqdn=NAME_OF_255), etag='"AQAAAA"')
    if not check_mode:
        fake.expect("PATCH", SETTINGS, body={"enabled": False})
        fake.expect("GET", SETTINGS, response=stored(enabled=False, fqdn=NAME_OF_255), etag='"AgAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "enabled": False}, check_mode=check_mode)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["authoritative_dns"] == stored(enabled=False, fqdn=NAME_OF_255)


def test_a_longer_name_the_cluster_already_holds_is_left_alone_by_a_task_that_does_not_declare_it(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(fqdn=NAME_OF_255), etag='"AQAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "enabled": True, "host_restrictions": []})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["authoritative_dns"]["fqdn"] == NAME_OF_255


def test_enabling_a_cluster_left_without_a_name_fails_before_any_write(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(enabled=False, fqdn=""), etag='"AQAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "enabled": True})

    assert result["failed"] is True
    assert "enabled: true needs fqdn" in result["msg"]
    assert writes(fake) == []


def test_the_longest_record_ttl_is_taken(fake_api, run_module):
    fake = fake_api()
    fake.serve("/openapi.json", openapi("record_ttl_seconds"))
    fake.expect("GET", SETTINGS, response=stored(), etag='"AQAAAA"')
    fake.expect("PATCH", SETTINGS, body={"record_ttl_seconds": 3600}, if_match=NO_HEADER)
    fake.expect("GET", SETTINGS, response=stored(record_ttl_seconds=3600), etag='"AgAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "record_ttl_seconds": 3600})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


@pytest.mark.parametrize("ttl", [-1, 3601])
def test_a_record_ttl_out_of_range_fails_before_any_request(fake_api, run_module, ttl):
    fake = fake_api()

    result = run_module(authoritative_dns, {**CONNECTION, "record_ttl_seconds": ttl})

    assert result["failed"] is True
    assert f"record_ttl_seconds: {ttl} is not between 0 and 3600" in result["msg"]
    assert fake.log == []


@pytest.mark.parametrize("entry", ["::ffff:192.0.2.0/120", "::ffff:192.0.2.1-::ffff:192.0.2.9"])
def test_an_ipv4_mapped_range_fails_before_any_request(fake_api, run_module, entry):
    """The cluster's form of a mapped range is not recorded, so the module asks for IPv4 rather than guess."""
    fake = fake_api()

    result = run_module(authoritative_dns, {**CONNECTION, "host_restrictions": [entry]})

    assert result["failed"] is True
    assert f"host_restrictions: '{entry}' is an IPv4-mapped range; write it as IPv4" in result["msg"]
    assert fake.log == []


@pytest.mark.parametrize("entry", ["corp.example.com", "10.0.0.256", "10.0.0.9-10.0.0.3", ""])
def test_a_restriction_that_is_not_an_address_range_fails_before_any_request(fake_api, run_module, entry):
    fake = fake_api()

    result = run_module(authoritative_dns, {**CONNECTION, "host_restrictions": ["10.0.0.1", entry]})

    assert result["failed"] is True
    assert f"host_restrictions: '{entry}' is not an address range" in result["msg"]
    assert fake.log == []


@pytest.mark.parametrize("option", [{"enabled": True}, {"fqdn": NAME}])
def test_the_name_terraform_owns_fails_before_any_request(fake_api, run_module, option):
    fake = fake_api()

    result = run_module(authoritative_dns, {**CONNECTION, **option, "terraform_owned_areas": ["network.floating_ips", "dns.fqdn"]})

    assert result["failed"] is True
    assert f"{next(iter(option))} is in dns.fqdn, which Terraform owns" in result["msg"]
    assert "take_over_from_terraform: true" in result["msg"]
    assert fake.log == []


def test_the_clients_stay_the_collections_while_terraform_owns_the_name(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(), etag='"AQAAAA"')
    fake.expect("PATCH", SETTINGS, body={"host_restrictions": ["10.0.0.0-10.255.255.255"]}, if_match=NO_HEADER)
    fake.expect("GET", SETTINGS, response=stored(host_restrictions=["10.0.0.0-10.255.255.255"]), etag='"AgAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "host_restrictions": ["10.0.0.0/8"], "terraform_owned_areas": ["dns.fqdn"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_take_over_from_terraform_sets_the_name_terraform_owns(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(fqdn="old.corp.example.com."), etag='"AQAAAA"')
    fake.expect("PATCH", SETTINGS, body={"fqdn": NAME}, if_match=NO_HEADER)
    fake.expect("GET", SETTINGS, response=stored(), etag='"AgAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "fqdn": NAME, "terraform_owned_areas": ["dns.fqdn"], "take_over_from_terraform": True})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["authoritative_dns"]["fqdn"] == NAME


@pytest.mark.parametrize("check_mode", [False, True], ids=["apply", "check_mode"])
def test_a_record_ttl_on_a_release_without_it_fails_before_the_settings_are_read(fake_api, run_module, check_mode):
    """7.10.0.3's settings have no TTL; a release that predates it may drop the field, so the module refuses first."""
    fake = fake_api(version="7.10.0.3")
    fake.expect("GET", "/openapi.json", response=openapi())

    result = run_module(authoritative_dns, {**CONNECTION, "enabled": True, "record_ttl_seconds": 60}, check_mode=check_mode)

    assert result["failed"] is True
    assert result["msg"] == "record_ttl_seconds requires Qumulo Core 7.10.3 or later; qumulo.example.com runs 7.10.0.3"
    assert [e.path for e in fake.log if not e.background] == ["/openapi.json"]


def test_the_default_record_ttl_replays_onto_a_release_without_it_unchanged(fake_api, run_module):
    """A capture of 7.10.3 or later holds record_ttl_seconds 0 where it was never set; 7.10.0.3 takes that capture back."""
    fake = fake_api(version="7.10.0.3")
    without_ttl = {key: value for key, value in stored().items() if key != "record_ttl_seconds"}
    fake.expect("GET", SETTINGS, response=without_ttl, etag='"AQAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "enabled": True, "fqdn": NAME, "host_restrictions": [], "record_ttl_seconds": 0})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["authoritative_dns"] == {**without_ttl, "record_ttl_seconds": None}
    assert writes(fake) == []


def test_settings_without_a_record_ttl_read_it_as_null(fake_api, run_module):
    fake = fake_api(version="7.10.0.3")
    fake.expect("GET", SETTINGS, response={"enabled": False, "fqdn": NAME, "host_restrictions": []}, etag='"AQAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "enabled": False}, check_mode=True)

    assert result["changed"] is False, result.get("msg")
    assert result["authoritative_dns"]["record_ttl_seconds"] is None


def test_a_record_ttl_of_0_is_written_over_a_stored_ttl_without_the_gate(fake_api, run_module):
    """0 needs no gate, and on a release that has the TTL it is enforced like any other value."""
    fake = fake_api()
    fake.expect("GET", SETTINGS, response=stored(record_ttl_seconds=60), etag='"AQAAAA"')
    fake.expect("PATCH", SETTINGS, body={"record_ttl_seconds": 0}, if_match=NO_HEADER)
    fake.expect("GET", SETTINGS, response=stored(), etag='"AgAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "record_ttl_seconds": 0})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert "/openapi.json" not in [e.path for e in fake.log]


def test_the_default_record_ttl_stays_off_the_wire_beside_another_change_on_a_release_without_it(fake_api, run_module):
    fake = fake_api(version="7.10.0.3")
    without_ttl = {key: value for key, value in stored(enabled=False).items() if key != "record_ttl_seconds"}
    fake.expect("GET", SETTINGS, response=without_ttl, etag='"AQAAAA"')
    fake.expect("PATCH", SETTINGS, body={"enabled": True}, if_match=NO_HEADER)
    fake.expect("GET", SETTINGS, response={**without_ttl, "enabled": True}, etag='"AgAAAA"')

    result = run_module(authoritative_dns, {**CONNECTION, "enabled": True, "record_ttl_seconds": 0})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["authoritative_dns"]["record_ttl_seconds"] is None
