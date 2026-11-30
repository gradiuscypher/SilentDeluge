# UniFi Network sightings

This opt-in collector reads one UniFi Network site through a direct local UniFi OS session. It sends `POST /api/auth/login` with a JSON username and password, then uses the returned `TOKEN` session cookie for two read-only requests to the same console:

| Evidence section | Request | Population |
| --- | --- | --- |
| `managed_devices` | `GET /proxy/network/api/s/{site}/stat/device` | Devices the controller reports for the site. |
| `connected_clients` | `GET /proxy/network/api/s/{site}/stat/sta` | Clients the controller reports connected at collection time. |

This is the local console session API, not the Network Integration API, the Site Manager API, or a compatibility promise from Ubiquiti. The collector does not discover sites, fall back to standalone Network login or an Integration API key, read client history, contact reported devices, or change their configuration.

These routes come from client implementations, not a published versioned API specification. [aiounifi's UniFi OS request test](https://github.com/Kane610/aiounifi/blob/bffdd06598b81aefe4de1d970eb834eba75b1ebd/tests/test_controller.py#L468-L495) asserts the login path and both full `GET` paths. [Art-of-WiFi's PHP client parses the `TOKEN` cookie](https://github.com/Art-of-WiFi/UniFi-API-client/blob/e1f7f63b541bbbb28fe51342d2349092d30fb82a/src/Client.php#L5027-L5054) and [implements UniFi OS logout](https://github.com/Art-of-WiFi/UniFi-API-client/blob/e1f7f63b541bbbb28fe51342d2349092d30fb82a/src/Client.php#L283-L301). [Unpoller's login implementation](https://github.com/unpoller/unifi/blob/master/unifi.go) notes that some consoles require forwarding the login CSRF token even for read-only requests.

The collector requests a non-remembered session (`rememberMe: false`), holds the cookie in memory for the run, and sends it only to the configured console. If login supplies an `X-CSRF-Token`, the collector also sends it on the session requests. Once signed in, it attempts `POST /api/auth/logout` after the reads; cleanup is best-effort and not a guarantee of server-side revocation. The collector does not retry requests. The socket inactivity timeout is 10 seconds, not an elapsed-time guarantee for the whole run.

## Configure privately

Start with a disabled configuration. The hostname, scope, and site short name below are synthetic:

```json
{
  "scope": "theatre-console/stage",
  "enabled": false,
  "base_url": "https://theatre-console.example.test",
  "site": "stage",
  "username_env": "SILENTDELUGE_UNIFI_USERNAME",
  "password_env": "SILENTDELUGE_UNIFI_PASSWORD"
}
```

- Set `scope` to a stable identifier for the approved console/site. Set `site` to the exact [short site name](https://github.com/Art-of-WiFi/UniFi-API-client/blob/e1f7f63b541bbbb28fe51342d2349092d30fb82a/README.md#L342-L349) used in `/api/s/{site}` (ASCII letters, digits, `_`, or `-`), not the display name or the Integration API site UUID. Confirm the short name against the actual console's Network site context with the operator. Use `default` only if the operator confirms that is the site's short name; there is no implicit default.
- `base_url` is the direct local HTTPS origin, with a hostname or IP and optional port, not an API path, URL with credentials, query, or fragment. The certificate must match the configured host and chain to a trusted CA. For a private CA set `ca_file` to its PEM trust bundle. Verification is mandatory; redirects are not followed and environment proxies are not used.
- Provision a dedicated **local-only** account. Supply the username and password via the named environment variables in the private collector process, using the private secret store or service manager. Do not put credentials in JSON, shell history, logs, or Git, or use a cloud SSO account, shared administrator, or default account. Turn collection on with `"enabled": true` only for an approved run after verifying effective privileges and endpoint trust.
- Optional `device_details` and `device_statistics` flags are independent and off unless set to JSON `true`. They retain additional fields from the same managed-device list; neither makes extra requests. Approve retention of the additional fields separately.

The [collection runner](COLLECTION.md) takes no declarations and writes `source`, `scope`, and a UTC collection time around the sections:

```sh
python3 collection.py unifi --config "$PRIVATE/unifi.json"
```

## Migrate from the Integration API collector

1. Stop old runs and disable the old configuration. Confirm the existing approved console/site and obtain its actual site short name; there is no UUID-to-short-name conversion. Replace `site_id` and `api_key_env` with `site`, `username_env`, and `password_env`. Review any `device_details` or `device_statistics` opt-ins before reusing them: they now project different fields from the list response, not separate per-device responses. Revoke the old dedicated key and remove it from the collector's environment and secret store when retiring that setup.
2. The runner still uses the version-1 evidence envelope, provider `unifi`, and the same two section names, but **Integration API UUIDs and local-session record IDs are not interchangeable**. Do not rewrite old IDs, relabel old captures, or join records from the two contracts based on MAC, IP, or name. Re-establish any downstream ID references from newly approved evidence.
3. Use a fresh web source ID for the local-session stream so incomplete first captures cannot reuse retained Integration API results as its last complete evidence. Keep `scope` if the approved boundary is unchanged. Update the source's `read` description to cover the local login and both site reads; keep credentials out of the description. Retire the old active stream and archive its evidence privately under the existing retention policy. Never import old Integration API reports into the new stream.

## Interpret the evidence

- A record's `id` is `unifi:<site short name>:<section>:<lowercase colon-delimited MAC>`. Use it within the envelope's `source` and `scope`. MAC is required for a usable sighting; there is no equivalent of the old UUID-based inventory for MAC-less VPN connections. Randomized or reused MACs can change or conflate sightings. Do not merge devices and clients or treat a MAC, IP, name, or uplink reference as proof of a person's identity or a physical path.
- Both sections retain `mac_address` plus available `name` and `ip_address`. Managed devices can include the controller-reported `model`, `state`, `supported`, `firmware_version`, and `firmware_updatable`. A support or firmware flag is not an independent product lifecycle or update check.
- Connected clients can include `type` (`WIRED` or `WIRELESS`), `connected_at` from the reported association time, and `uplink_device_id` as a managed-device ID. `access_type` (`GUEST` or `DEFAULT`) and, for guests, `guest_authorized` reflect controller flags, not independently verified account or network policy.
- Each section is one request, with no pagination and a 16 MiB body limit. Expect `meta.rc` of `ok` and a `data` array, as in [the upstream device list reader](https://github.com/ubiquiti-community/go-unifi/blob/be9b2a20ac5cf3c5dc2b34a35181ce1487930055/unifi/device.generated.go#L1543-L1564). Non-success, malformed, or oversized responses fail the section. Invalid rows and duplicate IDs prevent completeness; the first valid duplicate wins. Discovery devices explicitly reported as unadopted are outside the managed population.
- Outcomes are independent once signed in. `complete` includes a valid empty list. `partial` retains positive sightings from an incomplete read; `failed` means no usable sightings from an incomplete attempt. Disabled or invalid setup and failed login produce two `failed` sections. Read the outcomes, not the runner's exit status alone.
- A `partial` or `failed` attempt cannot establish absence or erase prior verified evidence. Even after a `complete` client list, a missing client has **unknown** inventory presence: there is no disconnected-client or historical inventory in this source. An offline managed device that is returned remains a positive sighting.
- Missing or unusable optional fields are omitted independently; valid `false` and zero values are kept. No raw payload, credentials, or session token is retained. Identifiers, addresses, names, topology and timing are private inventory.

### Optional managed-device fields

| Record object | Retained fields, when available |
| --- | --- |
| `details` | `provisioned_at`, parent `uplink_device_id`, `ports` (`index`, `state`, `speed_mbps`, `poe.enabled`), and `radios` (`frequency_ghz`, `channel`, `channel_width_mhz`). |
| `statistics` | `uptime_seconds`, `last_seen_at`, `load_average_1_min`, `load_average_5_min`, `load_average_15_min`, `cpu_utilization_pct`, and `memory_utilization_pct`. |

Each emitted object has `observed_at`, the collector's UTC observation time for the list response, not the device's sample time. Supported controller timestamps are converted from Unix seconds to ISO 8601 UTC. Controller-reported data may be stale, especially for an offline device. Link speeds are in megabits per second, not measured throughput; radio band labels use GHz and channel widths use MHz. CPU and memory utilization are percentages; load averages are not. A missing object is not a negative observation.

## Private acceptance before scheduling

1. Record the installed UniFi OS and Network versions, the approved console and short name, both approved reads, effective account permissions, and the revocation procedure in the private installation. Verify the console's TLS identity before sending any credentials. Inspect the account's actual grants and inherited roles for the selected site and across console/apps: require whole-site visibility for both reads, no access to other sites or unrelated management areas, and no write, ownership, or full-management privileges. A local-only label or success from a GET does not establish least privilege. See Ubiquiti's [local management guide](https://help.ui.com/hc/en-us/articles/28457353760919-UniFi-Local-Management) and [admin role guidance](https://help.ui.com/hc/en-us/articles/28692158912279-Adding-Admins-in-UniFi). UI labels and role capabilities vary; if the actual version or policy cannot provide and verify the restricted account, leave the source disabled. Do not test denied capabilities by attempting mutations or reads of unapproved sites.
2. With separate one-time operator approval, enable the private configuration for one run and keep the output restricted. Compare both outcomes and populations with an authorized operator's view of the same site at collection time. Include a reported offline device if one already exists. Note anything unsupported, stale, or unverified; do not change devices or clients to create a test case.
3. Approve unattended scheduling separately. To stop, disable the source, stop scheduled jobs, remove the private credential bindings, and revoke or remove the dedicated account and invalidate any outstanding console sessions using the installation's approved procedure. Retain evidence under the agreed private retention policy.

The repository's qualification is synthetic (`python3 -m unittest -v test_unifi_session test_source_unifi`, with no live console calls). No live UniFi OS/Network version pair, TLS identity, account role, or visibility has been qualified by this change.
