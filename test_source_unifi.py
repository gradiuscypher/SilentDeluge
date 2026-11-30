"""UniFi inventory projection over synthetic site-list payloads."""

from contextlib import nullcontext
from datetime import datetime, timedelta
import unittest
from unittest.mock import call, patch, sentinel

from source_unifi import collect


SITE = "stage-site"
HOST = "console.example.test"
PORT = 8443
HEADERS = {"Cookie": "TOKEN=synthetic-session", "X-CSRF-Token": "synthetic-csrf"}
CONFIG = {"enabled": True, "site": SITE}
DEVICE = "02:00:00:00:00:aa"
PARENT = "02:00:00:00:00:0b"
CLIENT = "02:00:00:00:00:0c"
PRIVATE = "synthetic-private-content"
MANAGED = "managed_devices"
CONNECTED = "connected_clients"


def page(*rows, **extra):
    return {"meta": {"rc": "ok"}, "data": list(rows), **extra}


def record(section, mac, **fields):
    return {"id": f"unifi:{SITE}:{section}:{mac}", "mac_address": mac, **fields}


def attempt(section, outcome, *records):
    return {"section": section, "outcome": outcome, "records": list(records)}


class UniFiTest(unittest.TestCase):
    def capture(self, devices, clients, **options):
        config = {**CONFIG, **options}
        settings = (HOST, PORT, SITE, HEADERS, sentinel.context)
        with (patch("source_unifi._session", return_value=nullcontext(settings)) as session,
              patch("source_unifi._get_json", side_effect=[devices, clients]) as get):
            sections = collect(config)
        session.assert_called_once_with(config)
        self.assertEqual(get.call_args_list, [
            call(HOST, PORT, sentinel.context, HEADERS, f"/proxy/network/api/s/{SITE}/stat/{suffix}",
                 max_bytes=16 * 1024 * 1024)
            for suffix in ("device", "sta")
        ])
        return sections

    def test_single_configured_site_lists_project_inventory(self):
        sections = self.capture(
            page({"mac": DEVICE.upper(), "adopted": True, "name": "Stage switch", "model": "US8",
                  "state": 0, "ip": "192.0.2.1", "version": "6.6.55", "unsupported": True,
                  "upgradable": False, "_id": PRIVATE, "x_authkey": PRIVATE, "serial": PRIVATE},
                 {"mac": PARENT, "adopted": True, "name": "Lobby AP", "state": 1},
                 {"adopted": False, "name": "Pending discovery"},
                 next="https://elsewhere.invalid/"),
            page({"mac": DEVICE, "name": "Ticket booth", "is_wired": True, "sw_mac": DEVICE.upper(),
                  "ap_mac": PARENT, "is_guest": False, "authorized": True, "hostname": PRIVATE},
                 {"mac": CLIENT, "name": "", "hostname": "Lobby tablet", "is_wired": False,
                  "ap_mac": PARENT, "sw_mac": DEVICE, "is_guest": True, "authorized": False,
                  "assoc_time": 1704067200, "essid": PRIVATE, "fixed_ip": PRIVATE, "network_id": PRIVATE}),
        )
        self.assertEqual(sections, [
            attempt(MANAGED, "complete",
                    record(MANAGED, DEVICE, name="Stage switch", model="US8", state="OFFLINE",
                           ip_address="192.0.2.1", firmware_version="6.6.55", supported=False,
                           firmware_updatable=False),
                    record(MANAGED, PARENT, name="Lobby AP", state="ONLINE")),
            attempt(CONNECTED, "complete",
                    record(CONNECTED, DEVICE, name="Ticket booth", type="WIRED", access_type="DEFAULT",
                           uplink_device_id=record(MANAGED, DEVICE)["id"]),
                    record(CONNECTED, CLIENT, name="Lobby tablet", type="WIRELESS", access_type="GUEST",
                           guest_authorized=False, uplink_device_id=record(MANAGED, PARENT)["id"],
                           connected_at="2024-01-01T00:00:00+00:00")),
        ])

    def test_in_row_enrichment_is_allowlisted_and_timestamped(self):
        devices = page({"mac": DEVICE, "adopted": True, "state": 0, "version": "6.6.55",
                        "provisioned_at": 1704067200, "last_seen": 1704070800, "uptime": 0,
                        "last_uplink": {"uplink_mac": CLIENT, "private": PRIVATE},
                        "uplink": {"uplink_mac": PARENT, "ip": PRIVATE, "rx_bytes": 42},
                        "port_table": [
                            {"port_idx": 0, "up": True, "speed": 1000, "port_poe": True, "poe_enable": False,
                             "mac_table": [PRIVATE], "poe_mode": PRIVATE, "portconf_id": PRIVATE},
                            {"port_idx": 1, "up": False, "speed": 0, "port_poe": False, "poe_enable": True},
                            {"port_idx": False}, None,
                        ],
                        "radio_table": [
                            {"radio": "na", "channel": 36, "ht": "40", "name": PRIVATE},
                            {"radio": "ng", "channel": 0, "ht": {"bad": PRIVATE}},
                            {"radio": [PRIVATE]}, {"radio": PRIVATE}, None,
                        ],
                        "radio_table_stats": [{"radio": "na", "tx_retries": 5, "tx_packets": 2}],
                        "system-stats": {"cpu": "0", "mem": "12.5", "uptime": "77", "private": PRIVATE},
                        "sys_stats": {"loadavg_1": "0.125", "loadavg_5": 0, "loadavg_15": 1.5,
                                      "mem_used": 123456}},
                       {"mac": PARENT, "system-stats": {"uptime": "7"}})
        clients = page({"mac": CLIENT, "uptime": 88, "port_table": [{"port_idx": 1}]})
        sections = self.capture(devices, clients, device_details=True, device_statistics=True)
        first, second = sections[0]["records"]
        observed = first["details"].pop("observed_at")
        self.assertEqual(datetime.fromisoformat(observed).utcoffset(), timedelta(0))
        self.assertEqual(first["statistics"].pop("observed_at"), observed)
        self.assertEqual(second["statistics"].pop("observed_at"), observed)
        self.assertEqual(sections, [
            attempt(MANAGED, "complete",
                    record(MANAGED, DEVICE, state="OFFLINE", firmware_version="6.6.55",
                           details={"provisioned_at": "2024-01-01T00:00:00+00:00",
                                    "uplink_device_id": record(MANAGED, PARENT)["id"],
                                    "ports": [{"index": 0, "state": "UP", "speed_mbps": 1000,
                                               "poe": {"enabled": False}},
                                              {"index": 1, "state": "DOWN", "speed_mbps": 0}],
                                    "radios": [{"frequency_ghz": "5", "channel": 36, "channel_width_mhz": 40},
                                               {"frequency_ghz": "2.4"}]},
                           statistics={"uptime_seconds": 0, "last_seen_at": "2024-01-01T01:00:00+00:00",
                                       "cpu_utilization_pct": 0, "memory_utilization_pct": 12.5,
                                       "load_average_1_min": 0.125, "load_average_5_min": 0,
                                       "load_average_15_min": 1.5}),
                    record(MANAGED, PARENT, statistics={"uptime_seconds": 7})),
            attempt(CONNECTED, "complete", record(CONNECTED, CLIENT)),
        ])

    def test_enrichment_options_are_independent_and_require_boolean_true(self):
        devices = page({"mac": DEVICE, "port_table": [{"port_idx": 1, "up": True}], "uptime": 7})
        for flags, keys in [
            ({}, set()),
            ({"device_details": "true", "device_statistics": 1}, set()),
            ({"device_details": True}, {"details"}),
            ({"device_statistics": True}, {"statistics"}),
        ]:
            with self.subTest(flags=flags):
                sections = self.capture(devices, page(), **flags)
                self.assertEqual(set(sections[0]["records"][0]) - {"id", "mac_address"}, keys)

    def test_invalid_optional_fields_do_not_lose_sightings(self):
        sections = self.capture(
            page({"mac": DEVICE, "state": True, "version": {"private": PRIVATE},
                  "unsupported": 1, "upgradable": 0, "last_seen": 1704067200000,
                  "provisioned_at": True, "uptime": False, "uplink": {"uplink_mac": "../other-site"},
                  "port_table": [{"port_idx": -1}], "radio_table": [{"radio": "unknown"}],
                  "system-stats": {"cpu": float("nan"), "mem": "101", "uptime": "-1"},
                  "sys_stats": {"loadavg_1": -1, "loadavg_5": False, "loadavg_15": "NaN"}}),
            page({"mac": CLIENT, "is_wired": 0, "ap_mac": PARENT, "assoc_time": False,
                  "is_guest": True, "authorized": 0}),
            device_details=True, device_statistics=True,
        )
        self.assertEqual(sections, [
            attempt(MANAGED, "complete", record(MANAGED, DEVICE)),
            attempt(CONNECTED, "complete", record(CONNECTED, CLIENT, access_type="GUEST")),
        ])

    def test_invalid_and_duplicate_rows_keep_only_first_valid_sightings(self):
        sections = self.capture(
            page({"mac": DEVICE, "name": {"private": PRIVATE}},
                 {"mac": DEVICE.upper(), "name": "Original"},
                 {"mac": DEVICE, "name": "Duplicate"},
                 {"mac": "bad-mac"}, None, {"mac": PARENT, "state": 5}),
            page({"_id": PRIVATE, "mac": None}, {"mac": CLIENT, "ip": [PRIVATE]}),
        )
        self.assertEqual(sections, [
            attempt(MANAGED, "partial", record(MANAGED, DEVICE, name="Original"),
                    record(MANAGED, PARENT, state="PROVISIONING")),
            attempt(CONNECTED, "failed"),
        ])

    def test_bad_list_envelopes_and_transport_failure_are_section_local(self):
        for bad_list in [
            TimeoutError(PRIVATE), ValueError(PRIVATE), [],
            {"data": []}, {"meta": {"rc": "ok"}},
            {"meta": {"rc": "ok"}, "data": {}},
            {"meta": {"rc": "error", "msg": PRIVATE}, "data": [{"mac": DEVICE}]},
        ]:
            with self.subTest(bad_list=bad_list):
                self.assertEqual(self.capture(bad_list, page({"mac": CLIENT})), [
                    attempt(MANAGED, "failed"),
                    attempt(CONNECTED, "complete", record(CONNECTED, CLIENT)),
                ])
        self.assertEqual(self.capture(page({"mac": DEVICE}), TimeoutError(PRIVATE)), [
            attempt(MANAGED, "complete", record(MANAGED, DEVICE)), attempt(CONNECTED, "failed"),
        ])

    def test_empty_connected_list_does_not_emit_a_disconnected_record(self):
        self.assertEqual(self.capture(page(), page({"mac": CLIENT}))[1],
                         attempt(CONNECTED, "complete", record(CONNECTED, CLIENT)))
        self.assertEqual(self.capture(page(), page())[1], attempt(CONNECTED, "complete"))
