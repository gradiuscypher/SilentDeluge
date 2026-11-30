# Baseline collection

```sh
python3 collection.py SOURCE --config PATH
```

Use Python 3.11+ and a JSON configuration object with a nonblank `scope`
string identifying the exact collection boundary (for example, an Incus
server/project, a UniFi controller/site, or a Linux asset). Other keys belong to
the selected provider. The runner passes it the object unchanged and takes no
declarations. `SOURCE` is `incus`, `unifi`, or `linux`.

The runner writes one JSON envelope to stdout: `schema_version` (`1`),
`source` (the CLI name), `scope` (from config), `timestamp` (the runner's UTC
collection time), and `sections`. Collection produces evidence, not a comparison
or a persisted inventory. Keep real configuration and evidence out of Git.

## Choose the source by the question

| Question | Provider and placement | Scope and authority | Setup and limitations |
|---|---|---|---|
| Which guests exist? What did the hypervisor configure? | `incus`: operator exports from the Incus side; the consumer reads a fixed-field file. A separate metrics capture supplies running sightings. | One named server/project. Whole-project visibility is required for absence. Metrics-only TLS grants no guest or inventory API access. | [Incus setup, example commands, certificate lifecycle](INCUS-SETUP.md) |
| What is installed or in use **inside** a guest? | `linux`: run unprivileged inside each enrolled VM or container, independent of hosting provider. Transfer the resulting envelope, not the host login. | One stable enrolled asset. Enable only the requested packs; procfs and cgroup counters describe different resource views. | [Linux packs, input paths, units and coverage](LINUX.md) |
| Which equipment and clients did a network controller see? | `unifi`: log in directly to the local UniFi OS console over verified TLS, then read the site's `stat/device` and `stat/sta` lists. | One approved console/site. Verify a dedicated local account has effective read-only access to that site only. A missing client is not absent. | [UniFi setup, migration, and revocation](UNIFI.md) |

An association between these observations grants no additional collection.
Keeping a source disconnected is a valid setup outcome when identity or trust
cannot be established.

## When an operator asks an agent to enroll a source

1. Identify the question, provider, exact scope, read locations, sections,
   permissions, retention destination and whether the request is one-time or
   recurring. Reuse an existing approved mapping where possible. A declaration
   or discovery is not a collection grant.
2. Read the provider guide above. Verify the source endpoint/host and the
   effective read-only identity before transmitting credentials. Use operator-
   controlled export where a consumer identity cannot enforce the necessary
   restrictions. Keep real keys, targets, mappings and reports outside Git.
3. Create the private config and make one accepted read using the approved
   identity. Inspect section outcomes, field **units**, capture times and scope;
   compare against the source's own view privately. An exit code is not evidence
   of complete coverage. Never change the source system to manufacture a test.
4. For saved reports, configure the corresponding import-only source and follow
   [the operator import procedure](WEB.md). Imported remote evidence must not
   enable local collection on the web server. Confirm a permitted user sees
   the right source, an unpermitted user cannot discover it through links or
   search, and replay doesn't give an old sighting a new date.
5. Record the private owner, config/reference locations, credential expiration,
   revocation instructions and gaps. Share only sanitized capability and
   verification status on GitHub. Scheduling, adding new packs, tracking a
   replacement asset and granting more users access are separate decisions.

## Adding a provider

1. Add a standard-library module named `source_<name>.py` and register its CLI
   name and module name in the fixed `_PROVIDERS` mapping in `collection.py`.
   Configuration cannot select a module or filesystem import path.
2. Implement `collect(config)` returning a list of dictionaries. Each has a
   `section` name, an `outcome` (`complete`, `partial`, or `failed`), and a
   `records` list of JSON objects with source-local fields. Stored evidence may
   also include a section-level `timestamp` with an explicit UTC offset. Use
   that evidence's original capture time, not the replay time; the runner
   preserves it and dates the outer envelope separately.
3. Document the provider's configuration, scope, and allowed reads. Use only
   explicitly configured, read-only access. Keep credentials out of evidence
   and prefer references instead of credential values in config. Providers
   must not print or log configuration, credentials, or raw error bodies.
4. Exercise the provider with synthetic inputs, including incomplete coverage.

`complete` asserts successful coverage of the entire population the section
represents within its scope. Only that outcome permits using omitted records as
evidence of absence, and only for that population and scope. Use `partial` for
incomplete coverage with usable evidence and `failed` when the section could
not be collected. Partial or failed sections never establish absence or erase
prior verified evidence. An empty `sections` list supplies no evidence.

Exit status `0` means the runner emitted a valid envelope, not that every
section was complete: read the outcomes. A CLI/configuration error, an import
or provider exception, or invalid provider output exits with status `2`, emits
no envelope, and reports a fixed diagnostic on stderr without input values or
exception details.
