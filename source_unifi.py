"""Passive inventory from one UniFi OS Network site using a local account."""

from contextlib import closing, contextmanager, suppress
from datetime import datetime, timezone
from http.client import HTTPException, HTTPSConnection
import json
from math import isfinite
import os
import re
import ssl
from urllib.parse import urlsplit


_LIST_BYTES = 16 * 1024 * 1024
_TIMEOUT = 10
_UNAVAILABLE = (HTTPException, OSError, ValueError, RecursionError)
_ORIGIN = re.compile(r"https://(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:.]+\])(?::[0-9]+)?/?")
_MAC = re.compile(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}")
_LISTS = (
    ("managed_devices", "/stat/device"),
    ("connected_clients", "/stat/sta"),
)
_DEVICE_STATES = (
    "OFFLINE", "ONLINE", "PENDING", "FIRMWARE_MISMATCH", "UPGRADING", "PROVISIONING",
    "HEARTBEAT_MISSED", "ADOPTING", "DELETING", "INFORM_ERROR", "ADOPTION_FAILED", "ISOLATED",
)
_RADIO_BANDS = {"ng": "2.4", "na": "5", "6e": "6"}
_DECIMAL = re.compile(r"[0-9]{1,19}(?:\.[0-9]{1,12})?")


def _credential(config, field):
    name = config.get(field)
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise ValueError("expected a credential environment variable name")
    value = os.environ.get(name)
    if not value:
        raise ValueError("missing UniFi local account credential")
    return value


@contextmanager
def _session(config):
    origin = config.get("base_url")
    if not isinstance(origin, str) or not _ORIGIN.fullmatch(origin):
        raise ValueError("expected a local HTTPS origin")
    url = urlsplit(origin)
    host, port = url.hostname, url.port
    if port == 0 or host.rstrip(".") in ("api.ui.com", "unifi.ui.com"):
        raise ValueError("expected a local HTTPS origin")
    site = config.get("site")
    if not isinstance(site, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", site):
        raise ValueError("expected a site short name")
    body = json.dumps({"username": _credential(config, "username_env"),
                       "password": _credential(config, "password_env"), "rememberMe": False})

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    if "ca_file" in config:
        ca_file = config["ca_file"]
        if not isinstance(ca_file, str) or not ca_file:
            raise ValueError("expected a CA file path")
        context.load_verify_locations(cafile=ca_file)
    port = port or 443
    with closing(HTTPSConnection(host, port, timeout=_TIMEOUT, context=context)) as conn:
        conn.request("POST", "/api/auth/login", body, {"Content-Type": "application/json"})
        with conn.getresponse() as response:
            if response.status != 200:
                raise ValueError("UniFi login failed")
            tokens = [value.partition(";")[0] for name, value in response.getheaders()
                      if name.lower() == "set-cookie" and value.startswith("TOKEN=")]
            if len(tokens) != 1 or not re.fullmatch(r"TOKEN=[A-Za-z0-9._~+=/-]+", tokens[0]):
                raise ValueError("missing or invalid UniFi session cookie")
            headers = {"Cookie": tokens[0], "Accept": "application/json"}
            csrf = response.getheader("X-Updated-CSRF-Token") or response.getheader("X-CSRF-Token")
            if csrf and re.fullmatch(r"[\x21-\x7e]+", csrf):
                headers["X-CSRF-Token"] = csrf
    try:
        yield host, port, site, headers, context
    finally:
        # A logout failure must not discard observations. Never retry with credentials.
        with suppress(*_UNAVAILABLE), closing(HTTPSConnection(host, port, timeout=_TIMEOUT, context=context)) as conn:
            conn.request("POST", "/api/auth/logout", headers=headers)
            conn.getresponse().close()


def _get_json(host, port, context, headers, path, *, max_bytes):
    # Direct HTTPS: no environment proxy and no interpretation of Location headers.
    with closing(HTTPSConnection(host, port, timeout=_TIMEOUT, context=context)) as conn:
        conn.request("GET", path, headers=headers)
        with conn.getresponse() as response:
            if response.status != 200:
                raise ValueError("UniFi read did not succeed")
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes or response.length not in (None, 0):
                raise ValueError("invalid UniFi response size")
            return json.loads(body)


def _page(raw):
    if (not isinstance(raw, dict) or not isinstance(meta := raw.get("meta"), dict)
            or meta.get("rc") != "ok" or not isinstance(data := raw.get("data"), list)):
        raise ValueError("invalid UniFi list response")
    return data


def _mac(value):
    return value.lower() if isinstance(value, str) and _MAC.fullmatch(value) else None


def _timestamp(value):
    # Legacy Network timestamps are Unix seconds, not the similarly named millisecond fields.
    if type(value) is int and 0 < value <= 253402300799:
        return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()
    return None


def _text(value):
    return isinstance(value, str) and bool(value)


def _uint(value):
    return type(value) is int and 0 <= value < 2**63


def _numeric(value):
    if isinstance(value, str) and _DECIMAL.fullmatch(value):
        value = float(value)
    if _uint(value) or (type(value) is float and isfinite(value) and value >= 0):
        return value
    return None


def _device_overview(record, raw):
    if type(state := raw.get("state")) is int and 0 <= state < len(_DEVICE_STATES):
        record["state"] = _DEVICE_STATES[state]
    if _text(version := raw.get("version")):
        record["firmware_version"] = version
    if type(unsupported := raw.get("unsupported")) is bool:
        record["supported"] = not unsupported
    if type(upgradable := raw.get("upgradable")) is bool:
        record["firmware_updatable"] = upgradable


def _client_overview(record, raw, device_prefix):
    if "name" not in record and _text(hostname := raw.get("hostname")):
        record["name"] = hostname
    if (connected := _timestamp(raw.get("assoc_time"))) is not None:
        record["connected_at"] = connected
    if type(wired := raw.get("is_wired")) is bool:
        record["type"] = "WIRED" if wired else "WIRELESS"
        if (uplink := _mac(raw.get("sw_mac" if wired else "ap_mac"))) is not None:
            record["uplink_device_id"] = f"{device_prefix}:{uplink}"
    if type(guest := raw.get("is_guest")) is bool:
        record["access_type"] = "GUEST" if guest else "DEFAULT"
        if guest and type(authorized := raw.get("authorized")) is bool:
            record["guest_authorized"] = authorized


def _port(raw):
    if not isinstance(raw, dict) or not _uint(index := raw.get("port_idx")):
        return None
    port = {"index": index}
    if type(up := raw.get("up")) is bool:
        port["state"] = "UP" if up else "DOWN"
    if _uint(speed := raw.get("speed")):
        port["speed_mbps"] = speed
    if raw.get("port_poe") is True and type(enabled := raw.get("poe_enable")) is bool:
        port["poe"] = {"enabled": enabled}
    return port


def _radio(raw):
    if not isinstance(raw, dict) or not isinstance(band := raw.get("radio"), str):
        return None
    if (frequency := _RADIO_BANDS.get(band)) is None:
        return None
    radio = {"frequency_ghz": frequency}
    if _uint(channel := raw.get("channel")) and channel > 0:
        radio["channel"] = channel
    width = raw.get("ht")
    if isinstance(width, str) and re.fullmatch(r"[0-9]{1,3}", width):
        width = int(width)
    if _uint(width) and width > 0:
        radio["channel_width_mhz"] = width
    return radio


def _details(raw, device_prefix):
    details = {}
    if (provisioned := _timestamp(raw.get("provisioned_at"))) is not None:
        details["provisioned_at"] = provisioned
    if isinstance(uplink := raw.get("uplink"), dict) and (parent := _mac(uplink.get("uplink_mac"))) is not None:
        details["uplink_device_id"] = f"{device_prefix}:{parent}"
    for source, target, project in (("port_table", "ports", _port), ("radio_table", "radios", _radio)):
        if isinstance(rows := raw.get(source), list):
            if projected := [row for item in rows if (row := project(item))]:
                details[target] = projected
    return details


def _statistics(raw):
    stats = {}
    if (last_seen := _timestamp(raw.get("last_seen"))) is not None:
        stats["last_seen_at"] = last_seen
    if _uint(uptime := raw.get("uptime")):
        stats["uptime_seconds"] = uptime
    if isinstance(system := raw.get("system-stats"), dict):
        if "uptime_seconds" not in stats:
            uptime = system.get("uptime")
            if isinstance(uptime, str) and re.fullmatch(r"[0-9]{1,19}", uptime):
                uptime = int(uptime)
            if _uint(uptime):
                stats["uptime_seconds"] = uptime
        for source, target in (("cpu", "cpu_utilization_pct"), ("mem", "memory_utilization_pct")):
            if (value := _numeric(system.get(source))) is not None and value <= 100:
                stats[target] = value
    if isinstance(load := raw.get("sys_stats"), dict):
        for minutes in (1, 5, 15):
            if (value := _numeric(load.get(f"loadavg_{minutes}"))) is not None:
                stats[f"load_average_{minutes}_min"] = value
    return stats


def _record(raw, prefix, device):
    if (mac := _mac(raw.get("mac"))) is None:
        raise ValueError("invalid UniFi MAC")
    record = {"id": f"{prefix}:{mac}", "mac_address": mac}
    for source, target in (("name", "name"), ("ip", "ip_address"), ("model", "model")):
        if source == "model" and not device:
            continue
        if (value := raw.get(source)) is not None:
            if not isinstance(value, str):
                raise ValueError("invalid UniFi record field")
            if value:
                record[target] = value
    return record


def _collect_list(settings, section, endpoint, config):
    host, port, site, headers, context = settings
    path = f"/proxy/network/api/s/{site}{endpoint}"
    try:
        data = _page(_get_json(host, port, context, headers, path, max_bytes=_LIST_BYTES))
    except _UNAVAILABLE:
        return {"section": section, "outcome": "failed", "records": []}

    prefix = f"unifi:{site}:{section}"
    device_prefix = f"unifi:{site}:managed_devices"
    device = section == "managed_devices"
    details = device and config.get("device_details") is True
    statistics = device and config.get("device_statistics") is True
    observed = datetime.now(timezone.utc).isoformat() if details or statistics else None
    records = {}
    complete = True
    for item in data:
        if not isinstance(item, dict):
            complete = False
            continue
        if device and item.get("adopted") is False:
            continue
        try:
            record = _record(item, prefix, device)
        except ValueError:
            complete = False
            continue
        ident = record["id"]
        if ident in records:
            complete = False
            continue
        if device:
            _device_overview(record, item)
            if details and (evidence := _details(item, device_prefix)):
                evidence["observed_at"] = observed
                record["details"] = evidence
            if statistics and (evidence := _statistics(item)):
                evidence["observed_at"] = observed
                record["statistics"] = evidence
        else:
            _client_overview(record, item, device_prefix)
        records[ident] = record
    outcome = "complete" if complete else "partial" if records else "failed"
    return {"section": section, "outcome": outcome, "records": list(records.values())}


def collect(config):
    """Return independent section attempts; never treat disconnected clients as absent."""
    if config.get("enabled") is True:
        try:
            with _session(config) as settings:
                return [_collect_list(settings, *listing, config) for listing in _LISTS]
        except _UNAVAILABLE:
            pass
    return [{"section": section, "outcome": "failed", "records": []} for section, _ in _LISTS]
