# 08 — Cisco Catalyst Center: Device Provisioning

> **Playbook:** [`playbooks/08_provision_devices.yml`](../playbooks/08_provision_devices.yml)  
> **Role:** [`roles/device_provisioning/`](../roles/device_provisioning/) — `tasks/main.yml`, included `tasks/provision_site.yml`, tunables in `defaults/main.yml`  
> **Shared role:** [`roles/catc_common/`](../roles/catc_common/) — loads and validates `settings.json` (imported by `device_provisioning` after authentication)  
> **Modules:** `ansible.builtin.uri` (all REST calls: auth, site lookup, device lookup, provision, task polling)  
> **API Endpoints:**  
> &nbsp;&nbsp;`POST /dna/system/api/v1/auth/token` — obtain short-lived JWT  
> &nbsp;&nbsp;`GET  /dna/intent/api/v1/site?name={hierarchy_path}` — resolve site UUID from full hierarchy path  
> &nbsp;&nbsp;`GET  /dna/intent/api/v1/network-device?managementIpAddress={ip}` — resolve device UUID and hostname  
> &nbsp;&nbsp;`GET  /dna/intent/api/v1/sda/provisionDevices?siteId={uuid}&limit=500` — check already-provisioned devices (idempotency)  
> &nbsp;&nbsp;`POST /dna/intent/api/v1/sda/provisionDevices` — provision batch of devices to site  
> &nbsp;&nbsp;`PUT  /dna/intent/api/v1/sda/provisionDevices` — re-provision already-provisioned devices (only with `force_reprovision=true`)  
> &nbsp;&nbsp;`GET  /dna/intent/api/v1/task/{taskId}` — poll async provision task until `endTime` set or `isError=true`; read each child task result  
> **Minimum Catalyst Center version:** 2.3.7.6  
> **Minimum Ansible version:** 2.15  
> **Authors:** Igor Manassypov — Systems Engineer (imanassy@cisco.com)  
> **Copyright © 2024–2026 Cisco Systems, Inc. All rights reserved.**

---

## Table of Contents

1. [Overview](#overview)
   - [What it does](#what-it-does)
   - [Why this step matters](#why-this-step-matters)
   - [Idempotency](#idempotency)
   - [Logical Flow](#logical-flow)
2. [Prerequisites](#prerequisites)
3. [Directory Structure](#directory-structure)
4. [Installation](#installation)
5. [Configuration](#configuration)
   - [Inventory](#inventory)
   - [Vault (Credentials)](#vault-credentials)
6. [Input Data Structure — `settings.json`](#input-data-structure--settingsjson)
7. [How It Works](#how-it-works)
   - [Main Playbook Walkthrough](#main-playbook-walkthrough)
     - [Step 1: Authenticate to Catalyst Center](#step-1-authenticate-to-catalyst-center)
     - [Step 2: Load and Validate Input Data](#step-2-load-and-validate-input-data)
     - [Step 3: Build Per-Site Device Map](#step-3-build-per-site-device-map)
     - [Step 4: Process Each Site](#step-4-process-each-site)
   - [Per-Site Task Walkthrough — `roles/device_provisioning/tasks/provision_site.yml`](#per-site-task-walkthrough--rolesdevice_provisioningtasksprovision_siteyml)
     - [Step A: Resolve Site UUID](#step-a-resolve-site-uuid)
     - [Step B: Resolve Device UUIDs](#step-b-resolve-device-uuids)
     - [Step C: Check Already-Provisioned State](#step-c-check-already-provisioned-state)
     - [Step D: Build Provision Payload](#step-d-build-provision-payload)
     - [Step E: Submit Provision Request](#step-e-submit-provision-request)
     - [Step F: Poll Async Task](#step-f-poll-async-task)
     - [Step G: Summary and Error Propagation](#step-g-summary-and-error-propagation)
     - [Step H: Child Task Results](#step-h-child-task-results)
8. [API Payload Reference](#api-payload-reference)
9. [Why Direct REST API Calls?](#why-direct-rest-api-calls)
10. [Running the Playbook](#running-the-playbook)
11. [Debug Mode](#debug-mode)
12. [Expected Output](#expected-output)
13. [Playbook Ordering Dependency](#playbook-ordering-dependency)
14. [Troubleshooting](#troubleshooting)

---

## Overview

This playbook **provisions managed network devices to their assigned sites** in Cisco Catalyst Center using the SDA `provisionDevices` REST API. Provisioning is the required step that pushes site-level network settings (AAA, syslog, NTP, SNMP, netflow) and licensing configuration to devices — without it, Day-N templates cannot be applied.

The playbook is data-driven: it reads the central `settings.json` file used across the entire automation suite, extracts every project entry that has a non-empty `device_list`, reconstructs the target site hierarchy path from the split `HierarchyParent/Area/Bldg/Floor` fields, and submits a batched provisioning request per site.

### What it does

| Action | Mechanism |
|--------|-----------|
| Authenticates once for all REST calls | `ansible.builtin.uri` — `POST /v1/auth/token` |
| Loads and validates input JSON (after authentication) | `catc_common` role: `lookup('file', path) \| from_json` + `assert` |
| Groups devices by their target site path | `set_fact` with Jinja2 dict-building loop |
| Resolves site UUID from hierarchy path | `GET /v1/site?name=<encoded_path>` |
| Resolves device UUID from management IP | `GET /v1/network-device?managementIpAddress=<ip>` |
| Checks already-provisioned state per site | `GET /v1/sda/provisionDevices?siteId=<uuid>&limit=500` |
| Skips already-provisioned devices (idempotent) | Jinja2 set-difference in `_provision_payload` build |
| Submits batch provision request per site | `ansible.builtin.uri` — `POST /v1/sda/provisionDevices` |
| Re-provisions already-provisioned devices when `force_reprovision=true` | `ansible.builtin.uri` — `PUT /v1/sda/provisionDevices` |
| Polls async task to completion | `ansible.builtin.uri` with `until` + `retries` |
| Reports per-site provisioning result | `debug` with structured summary block; `fail` if a task failed or timed out |
| Reports each device's provisioning result | `ansible.builtin.uri` — `GET /v1/task/<childTaskId>` per child task |

### Why this step matters

Device provisioning in Catalyst Center is more than just "putting a device on a site". When you provision a device, CatC:

1. **Pushes site-level network settings** — DNS, NTP, SNMP, syslog, netflow, AAA servers — configured in stage 02 (Settings) are applied to the device at this point.
2. **Establishes the SDA provisioning record** — creates a CatC-internal record that links the `networkDeviceId` to a `siteId`. This record is required by the Day-N composite template deployment pipeline (stage 09) to validate device ownership.
3. **Enables template association** — the Network Profile (stage 07) attached Day-N templates to the site; provisioning is what causes CatC to associate those templates with the physical devices.

> [!IMPORTANT]
> **Provisioning via the SDA API does NOT apply CLI templates to devices.**
> This step pushes site-level network settings (NTP, DNS, SNMP, AAA, etc.) and creates the internal CatC provisioning record — but it does **not** render or push any Jinja2/CLI templates. CLI template configuration is applied in the next step: **[09 — Composite Template Deployment](09-composite-deployment.md)**. If you skip stage 09, devices will have site settings but will be missing their full Day-N configuration (VRFs, loopbacks, overlay, NVE, multicast, etc.).

> **Ordering is critical.** This playbook must run **after** stage 07 ([Network Profile](07-network-profile.md)) and **before** stage 09 ([Composite Template Deployment](09-composite-deployment.md)). See [Playbook Ordering Dependency](#playbook-ordering-dependency).

### Idempotency

The playbook is safe to run more than once. Before submitting a provision request, it queries CatC for all devices already provisioned at each target site. Devices found in that list are skipped, listed by the `Report skipped (already provisioned) devices` task and counted in the summary. Set `force_reprovision: true` (default `false` in [`roles/device_provisioning/defaults/main.yml`](../roles/device_provisioning/defaults/main.yml); override in `inventory.yml` or pass `-e force_reprovision=true` at runtime) to re-trigger provisioning for devices that are already provisioned; they are sent with `PUT` instead of `POST`.

---

## API Endpoints and Modules Summary

### Modules Summary

| Collection | Module | Purpose in this playbook | Module Docs |
|---|---|---|---|
| ansible.builtin | uri | Handles all CatC REST interactions: auth, lookups, provisioning, and async task polling | ansible-core: [uri](https://docs.ansible.com/ansible/latest/collections/ansible/builtin/uri_module.html) |

### Endpoint Summary by Phase

| Phase | HTTP | Endpoint | Why it is used | API Docs |
|---|---|---|---|---|
| Auth | POST | /dna/system/api/v1/auth/token | Obtain JWT used by all subsequent REST calls | CatC 2.3.7.9: [Authentication](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/authentication) |
| Site UUID lookup | GET | /dna/intent/api/v1/site?name={hierarchy_path} | Resolve site UUID for provisioning target | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Device UUID lookup | GET | /dna/intent/api/v1/network-device?managementIpAddress={ip} | Resolve each target device ID and hostname | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Existing provisioned state | GET | /dna/intent/api/v1/sda/provisionDevices?siteId={uuid}&limit=500 | Enforce idempotency by skipping already provisioned devices | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Provision submit | POST | /dna/intent/api/v1/sda/provisionDevices | Submit batch provision request for devices not yet provisioned | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Re-provision submit | PUT | /dna/intent/api/v1/sda/provisionDevices | Re-provision already-provisioned devices, only when `force_reprovision=true` | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Task polling | GET | /dna/intent/api/v1/task/{taskId} | Wait for async job completion and capture final status; then read each child task result | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |

### Notes

- This workflow intentionally uses direct REST for full control of payload and idempotency checks.
- Async task polling is mandatory because provision API responses are not final operation status.

### Logical Flow

The diagram below shows every decision point and state transition from startup to completion:

![Logical Flow](diagrams/08-provision-devices-logical-flow.png)

> Source: [`diagrams/08-provision-devices-logical-flow.drawio`](diagrams/08-provision-devices-logical-flow.drawio). Edit it in draw.io, then re-export the PNG from `docs/`: `drawio --export --format png --scale 2 --border 0 --output diagrams/08-provision-devices-logical-flow.png diagrams/08-provision-devices-logical-flow.drawio`

---

## Prerequisites

| Requirement | Version / Detail |
|-------------|-----------------|
| Ansible | ≥ 2.15 |
| Python | ≥ 3.9 |
| `cisco.dnac` collection | 6.46.0 (see the shared `requirements.yml`) |
| Catalyst Center | ≥ 2.3.7.6 |
| Site Hierarchy | Must exist (stage 01) |
| Devices | Must be discovered and managed (stage 04) |
| Credentials | Must be assigned to the site (stage 03) |
| Network settings | Must be configured for the site (stage 02) |
| Network Profile | Must be created and assigned (stage 07) |
| `settings.json` | At least one project entry must have a non-empty `device_list` |
| Vault password file | `~/.vault_pass` (set as `vault_password_file` in the shared `ansible.cfg`) |

---

## Directory Structure

Stage 08 files inside the shared Ansible project:

```
Support/Resources/Ansible/
├── ansible.cfg                 # Shared: inventory, roles_path, vault_password_file=~/.vault_pass, result format
├── inventory.yml               # Shared: connection params (catc_*, derived dnac_*), input path
├── requirements.txt            # Shared Python pip dependencies
├── requirements.yml            # Shared Ansible Galaxy collections (includes the cisco.dnac pin)
├── group_vars/
│   └── all/
│       ├── vault.yml           # Shared encrypted CatC credentials (git-ignored)
│       └── vault.yml.example   # Template for vault.yml
├── playbooks/
│   └── 08_provision_devices.yml  # Playbook: runs the device_provisioning role
├── roles/
│   ├── catc_common/            # Shared: loads and validates settings.json (imported after authentication)
│   │   └── tasks/
│   │       ├── main.yml
│   │       └── load_settings.yml
│   └── device_provisioning/
│       ├── defaults/
│       │   └── main.yml        # Behavioural flags: force_reprovision, task_poll_retries, task_poll_delay
│       └── tasks/
│           ├── main.yml            # Authenticates, imports catc_common, loops per site
│           └── provision_site.yml  # Per-site task — resolves UUIDs, checks state, provisions
└── docs/
    ├── 08-provision-devices.md # This document
    └── diagrams/
        ├── 08-provision-devices-logical-flow.drawio  # draw.io source — edit in draw.io, then re-export the PNG
        └── 08-provision-devices-logical-flow.png  # Rendered flowchart (referenced by this doc)
```

Links: [ansible.cfg](../ansible.cfg) · [inventory.yml](../inventory.yml) · [vault.yml.example](../group_vars/all/vault.yml.example) · [requirements.txt](../requirements.txt) · [requirements.yml](../requirements.yml) · [08_provision_devices.yml](../playbooks/08_provision_devices.yml) · [catc_common/tasks/load_settings.yml](../roles/catc_common/tasks/load_settings.yml) · [device_provisioning/defaults/main.yml](../roles/device_provisioning/defaults/main.yml) · [device_provisioning/tasks/main.yml](../roles/device_provisioning/tasks/main.yml) · [provision_site.yml](../roles/device_provisioning/tasks/provision_site.yml)

---

## Installation

```bash
# 1. Clone the repository (if not already done)
git clone <repo-url>
cd "Support/Resources/Ansible"

# 2. Install the required Python packages and Ansible collections (shared files)
pip install -r requirements.txt
ansible-galaxy collection install -r requirements.yml

# 3. Create and encrypt the shared vault (once for all stages; skip if it already exists)
cp group_vars/all/vault.yml.example group_vars/all/vault.yml
# Edit group_vars/all/vault.yml with actual CatC credentials
ansible-vault encrypt group_vars/all/vault.yml
head -1 group_vars/all/vault.yml   # Expect: $ANSIBLE_VAULT;1.1;AES256
```

---

## Configuration

### Inventory

Connection settings and the input path are in the shared [`inventory.yml`](../inventory.yml) (host `catalyst_center`). The behavioural flags are role defaults in [`roles/device_provisioning/defaults/main.yml`](../roles/device_provisioning/defaults/main.yml); override them in `inventory.yml` or with `-e`. No other files need to be edited for standard operation.

| Variable | Where | Default | Description |
|----------|-------|---------|-------------|
| `dnac_host` | `inventory.yml` (from `catc_host`) | `198.18.129.100` | Catalyst Center management IP or hostname |
| `dnac_port` | `inventory.yml` (from `catc_port`) | `443` | HTTPS port |
| `dnac_version` | `inventory.yml` (from `catc_version`) | `2.3.7.9` | CatC API version reported by the SDK |
| `dnac_verify` | `inventory.yml` (from `catc_verify`) | `false` | Set `catc_verify: true` to enforce TLS certificate validation |
| `dnac_debug` | `inventory.yml` (from `catc_debug`) | `false` | Enable SDK debug logging |
| `dnac_log` | `inventory.yml` | `true` | Enable collection-level logging |
| `dnac_log_level` | `inventory.yml` | `INFO` | Log verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `settings_json_path` | `inventory.yml` | `../../../Projects/BGP_EVPN/Settings/settings.json` | Path to the input JSON file. Relative paths are resolved from `Support/Resources/Ansible` (the inventory folder) by the `catc_common` role |
| `force_reprovision` | role defaults | `false` | Re-provision devices already provisioned at the target site |
| `task_poll_retries` | role defaults | `36` | Maximum poll attempts before giving up on an async task |
| `task_poll_delay` | role defaults | `5` | Seconds between poll attempts (36 × 5 s = 3 minutes maximum) |

### Vault (Credentials)

Keys used by this stage in the shared `group_vars/all/vault.yml` (Ansible loads it automatically). `inventory.yml` maps them to `dnac_username` / `dnac_password`:

```yaml
# group_vars/all/vault.yml (encrypted)
catc_username: "admin"
catc_password: "your_catc_password_here"
```

The shared `ansible.cfg` reads the vault password from `~/.vault_pass`. Create it before running if it does not exist yet:

```bash
echo 'YourVaultPassword' > ~/.vault_pass
chmod 600 ~/.vault_pass
```

---

## Input Data Structure — `settings.json`

The playbook reads from the shared `settings.json` file.  Each entry in the `project` array that has a non-empty `device_list` contributes to the provisioning run.

```json
{
  "project": [
    {
      "HierarchyParent": "Global/PODS",
      "HierarchyArea":   "POD 0",
      "HierarchyBldg":   "Building P0",
      "HierarchyFloor":  "Floor 1",
      "device_list": "198.19.1.1,198.19.1.2,198.19.1.3,198.19.1.4,198.19.1.5,198.19.1.6"
    }
  ]
}
```

### Relevant Fields

| Field | Required | Description |
|-------|----------|-------------|
| `HierarchyParent` | No | Root of the site path (e.g. `Global/PODS`); `Global` if omitted |
| `HierarchyArea` | Conditional | Area name; omit for flat hierarchies |
| `HierarchyBldg` | Conditional | Building name |
| `HierarchyFloor` | Conditional | Floor name (deepest level used if present) |
| `device_list` | Yes | Comma-separated list of management IP addresses to provision |

The playbook reconstructs the full site path from these four fields:

```
Global/PODS + POD 0 + Building P0 + Floor 1
→ "Global/PODS/POD 0/Building P0/Floor 1"
```

> **Tip:** Entries without a `device_list` key (or with an empty string) are silently skipped.

---

## How It Works

### Main Playbook Walkthrough

#### Step 1: Authenticate to Catalyst Center

```yaml
- name: Authenticate to Catalyst Center
- name: Store auth token
```

A `POST /dna/system/api/v1/auth/token` call with HTTP Basic credentials returns a short-lived JWT.  The token is cached in `_catc_token` with `no_log: true` and reused for every subsequent REST call in the run. This is the first task of the `device_provisioning` role — if authentication fails the play aborts before any data is loaded.

#### Step 2: Load and Validate Input Data

```yaml
- name: Load and validate settings.json
  ansible.builtin.import_role:
    name: catc_common
```

After authentication, the `device_provisioning` role imports the shared `catc_common` role ([`roles/catc_common/tasks/load_settings.yml`](../roles/catc_common/tasks/load_settings.yml)). It stops the play if `settings_json_path` is not set, then resolves the path to `settings.json` to an absolute path (absolute paths pass through; relative paths, including ones passed via `-e`, are resolved from `Support/Resources/Ansible`). It then loads and validates the JSON, asserting that the `project` array is non-empty.

#### Step 3: Build Per-Site Device Map

```yaml
- name: Build per-site device map
- name: Validate site device map is non-empty
```

Iterates all project entries and groups device IPs by their reconstructed site path into `_site_device_map`:

```python
{
  "Global/PODS/POD 0/Building P0/Floor 1": [
    "198.19.1.1", "198.19.1.2", "198.19.1.3",
    "198.19.1.4", "198.19.1.5", "198.19.1.6"
  ]
}
```

Multiple project entries that share the same site path are merged into a single site key. `Validate site device map is non-empty` then stops the play with `No entries with device_list found in input JSON.` if no entry has a `device_list`.

#### Step 4: Process Each Site

```yaml
- name: Process device provisioning for each site
  ansible.builtin.include_tasks: provision_site.yml
  loop: "{{ _site_device_map | dict2items }}"
  loop_control:
    loop_var: site_entry
    label: "{{ site_entry.key }}"
```

For each site in `_site_device_map`, `roles/device_provisioning/tasks/provision_site.yml` is called with `site_entry.key` (the site path) and `site_entry.value` (the device IP list).

---

### Per-Site Task Walkthrough — `roles/device_provisioning/tasks/provision_site.yml`

#### Step A: Resolve Site UUID

```
GET /dna/intent/api/v1/site?name=<url-encoded-site-path>
```

The `name` query parameter accepts the full slash-delimited hierarchy path (URL-encoded by the `| urlencode` Jinja2 filter). CatC returns an array of matching site objects; the first element's `id` field is the site UUID stored in `_site_uuid`. If the array is empty, `Assert site found` stops the play: the site hierarchy must be created first (stage 01).

**Example response excerpt:**
```json
{
  "response": [
    {
      "id": "9e7a5a8e-1c4b-4e7f-a3b2-1d2e3f4a5b6c",
      "name": "Floor 1",
      "siteHierarchy": "Global/PODS/POD 0/Building P0/Floor 1"
    }
  ]
}
```

#### Step B: Resolve Device UUIDs

```
GET /dna/intent/api/v1/network-device?managementIpAddress=<ip>
```

One API call per IP address in `site_entry.value`.  The results are assembled into `_device_uuid_map`:

```python
{
  "198.19.1.1": { "uuid": "abc123...", "hostname": "POD0-SPINE-1" },
  "198.19.1.2": { "uuid": "def456...", "hostname": "POD0-SPINE-2" },
  ...
}
```

An `assert` task validates that every IP resolved to a device UUID — a missing UUID means the device is not yet discovered, and the play fails with a descriptive error.

#### Step C: Check Already-Provisioned State

```
GET /dna/intent/api/v1/sda/provisionDevices?siteId=<uuid>&limit=500
```

Fetches all currently provisioned devices at this site in a single call (up to 500).  The response's `networkDeviceId` values are collected into `_already_provisioned_ids`, and `_already_provisioned_record_map` maps each one to its provisioning record `id` (the PUT in Step E needs it). These drive the idempotency filter in Step D.

**Example response excerpt:**
```json
{
  "response": [
    { "networkDeviceId": "abc123...", "siteId": "9e7a5a8e-..." },
    { "networkDeviceId": "def456...", "siteId": "9e7a5a8e-..." }
  ]
}
```

#### Step D: Build Provision Payload

```yaml
- name: "Build provision and re-provision payloads | {{ site_entry.key }}"
```

Three lists are built simultaneously:

- **`_provision_payload`** — devices that are not provisioned yet (UUID not found in `_already_provisioned_ids`); sent with `POST`.
- **`_reprovision_payload`** — devices that are already provisioned, only when `force_reprovision=true`; sent with `PUT`, and each entry also carries the provisioning record `id`.
- **`_skipped_ips`** — devices that are already provisioned when `force_reprovision=false`; the `Report skipped (already provisioned) devices` task lists them.

```python
# _provision_payload (send to API)
[
  { "networkDeviceId": "abc123...", "siteId": "9e7a5a8e-..." },
  { "networkDeviceId": "def456...", "siteId": "9e7a5a8e-..." }
]
```

If both payloads are empty (all devices already provisioned and `force_reprovision=false`), Steps E, F and H are skipped and the summary reports `SKIPPED`.

#### Step E: Submit Provision Request

```
POST /dna/intent/api/v1/sda/provisionDevices
PUT  /dna/intent/api/v1/sda/provisionDevices
```

The POST is sent only if `_provision_payload` is not empty, and the PUT only if `_reprovision_payload` is not empty. CatC returns `NCHS20405` if POST is used on an already-provisioned device, which is why re-provisions use PUT.

**Request body** — array of `{ networkDeviceId, siteId }` pairs for every device that needs provisioning (the PUT body adds the provisioning record `id` to each entry):

```json
[
  { "networkDeviceId": "abc123-...", "siteId": "9e7a5a8e-..." },
  { "networkDeviceId": "def456-...", "siteId": "9e7a5a8e-..." },
  { "networkDeviceId": "ghi789-...", "siteId": "9e7a5a8e-..." }
]
```

**Response (HTTP 202 Accepted):**

```json
{
  "version": "1.0",
  "response": {
    "taskId": "0134bb41-7e01-4e26-b2f3-b5d8c9a7e101",
    "url": "/api/v1/task/0134bb41-7e01-4e26-b2f3-b5d8c9a7e101"
  }
}
```

Each request that is sent must return a `taskId`: `Assert task ID received from POST provision` and `Assert task ID received from PUT re-provision` stop the play otherwise, showing the HTTP status and response body. Each `taskId` drives the polling loop in Step F.

#### Step F: Poll Async Task

```
GET /dna/intent/api/v1/task/<taskId>
```

Uses Ansible's `until/retries/delay` loop to poll the task endpoint. The POST task and the PUT task are polled separately (`Poll POST provision task`, `Poll PUT re-provision task`).  The loop exits when:

- `response.endTime` is defined (task completed — success or eventual failure), **or**
- `response.isError = true` (task errored immediately)

The maximum wait time is `task_poll_retries × task_poll_delay` seconds (default: 36 × 5 s = **3 minutes**). Both poll tasks have `ignore_errors: true`, so a task that is still running when polling stops does not end the play here; Step G reports it as `TIMEOUT` and fails.

#### Step G: Summary and Error Propagation

A structured summary block is printed for every site:

```
┌─────────────────────────────────────────────────────────────────┐
│ Site          : Global/PODS/POD 0/Building P0/Floor 1
│ Status        : SUCCESS
│ New (POST)    : 4 device(s)
│ Reprov (PUT)  : 0 device(s)
│ Skipped       : 2 device(s) — already provisioned
│ POST task ID  : 0134bb41-7e01-4e26-b2f3-b5d8c9a7e101
│ PUT task ID   : N/A
│ Progress      : Completed provision of 4 devices
│ Error         : none
└─────────────────────────────────────────────────────────────────┘
```

`Status` is `SUCCESS`, `FAILURE` (a task reported `isError=true`), `TIMEOUT — task still running after polling stopped` (a submitted task reported neither `endTime` nor `isError`), or `SKIPPED — all devices already provisioned at this site`. For a timeout, `Error` reads `task did not finish within task_poll_retries x task_poll_delay seconds`.

If either task reported `isError=true` or timed out, `Fail play if any provisioning task failed or timed out | <site>` halts the play. Its message gives the POST and PUT `failureReason` and, for a timeout, how many polls ran and how far apart, with a hint to check the task in Catalyst Center or raise `task_poll_retries`.

#### Step H: Child Task Results

When something was submitted, the child task IDs are read from the `progress` field of the POST and PUT tasks (`Extract child task IDs from POST and PUT parent tasks`). `Fetch child task results` then calls `GET /dna/intent/api/v1/task/<childId>` for each one, and `Per-device provisioning task results` prints one line per child task with its task ID, status (`SUCCESS` or `FAILURE`), detail and task URL.

---

## API Payload Reference

### POST /dna/intent/api/v1/sda/provisionDevices

**Request Headers:**

| Header | Value |
|--------|-------|
| `X-Auth-Token` | JWT from `/dna/system/api/v1/auth/token` |
| `Content-Type` | `application/json` |

**Request Body:**

```json
[
  {
    "networkDeviceId": "<device-uuid>",
    "siteId": "<site-uuid>"
  }
]
```

| Field | Type | Description |
|-------|------|-------------|
| `networkDeviceId` | string (UUID) | UUID of the network device from `/network-device` API |
| `siteId` | string (UUID) | UUID of the target site from `/site` API |

**Response (202 Accepted):**

```json
{
  "version": "1.0",
  "response": {
    "taskId": "<task-uuid>",
    "url": "/api/v1/task/<task-uuid>"
  }
}
```

**Task completion response (200 OK):**

```json
{
  "response": {
    "taskId": "<task-uuid>",
    "startTime": 1711612800000,
    "endTime": 1711612860000,
    "isError": false,
    "progress": "Completed provision of 4 devices",
    "failureReason": ""
  }
}
```

---

## Why Direct REST API Calls?

This playbook uses `ansible.builtin.uri` for all Catalyst Center interactions rather than `cisco.dnac` Ansible modules. The reasons:

1. **The `cisco.dnac.provision_wired_device` module** targets the legacy SDA-fabric "Provision Wired Device" endpoint, not the v1 `/dna/intent/api/v1/sda/provisionDevices` endpoint used here. Using the wrong endpoint can silently succeed while producing incorrect provisioning state.

2. **Idempotency check** — the custom `GET /sda/provisionDevices?siteId=…` call before the POST (and the PUT for re-provisions) is not possible through the module interface without additional workarounds.

3. **Full payload control** — direct REST calls expose every field in the request and response, making the playbook easier to debug and extend.

4. **Consistency** — the same pattern is used in stage 09 (Composite Template Deployment) and throughout the lab series for all operations where the Ansible module does not fully expose the API.

---

## Running the Playbook

Run every command from the Ansible root. `ansible.cfg` supplies the inventory and the vault password file.

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
```

### Basic run (uses inventory and role defaults)

```bash
ansible-playbook playbooks/08_provision_devices.yml
```

### Override input file path

```bash
ansible-playbook playbooks/08_provision_devices.yml \
  -e settings_json_path=/path/to/your/settings.json
```

### Force re-provision already-provisioned devices

```bash
ansible-playbook playbooks/08_provision_devices.yml \
  -e force_reprovision=true
```

### Syntax check (no vault needed)

```bash
ansible-playbook playbooks/08_provision_devices.yml --syntax-check
```

### Verbose run

This is a normal run that calls the API; there is no dry-run mode.

```bash
ansible-playbook playbooks/08_provision_devices.yml \
  -e '{"force_reprovision": false}' \
  -v
```

---

## Debug Mode

Stage 08 has no debug tasks. It calls the Catalyst Center REST API with `ansible.builtin.uri`, so `catc_debug` does not change its output. When a call fails, the failure message shows the HTTP status and response body, or the task `failureReason`. When a task is still running after polling stops, the message says how many polls ran.

---

## Expected Output

A successful run against a single site with 6 devices (2 already provisioned) looks like this:

```
TASK [catc_common : Validate that project key exists in settings data] *********
ok: [catalyst_center] => Settings data loaded — 1 entries found.

TASK [device_provisioning : Validate site device map is non-empty] *************
ok: [catalyst_center] => 1 site(s) / 6 device(s) to provision.

TASK [device_provisioning : Report skipped (already provisioned) devices | Global/PODS/POD 0/Building P0/Floor 1]
ok: [catalyst_center] =>
  msg: Skipping 2 already-provisioned device(s) (set force_reprovision=true to override): 198.19.1.5, 198.19.1.6

TASK [device_provisioning : Poll POST provision task | Global/PODS/POD 0/Building P0/Floor 1]
FAILED - RETRYING: ... (34 retries left)
FAILED - RETRYING: ... (33 retries left)
ok: [catalyst_center]

TASK [device_provisioning : Provisioning result summary | Global/PODS/POD 0/Building P0/Floor 1]
ok: [catalyst_center] =>
  msg:
    - ┌─────────────────────────────────────────────────────────────────┐
    - │ Site          : Global/PODS/POD 0/Building P0/Floor 1
    - │ Status        : SUCCESS
    - │ New (POST)    : 4 device(s)
    - │ Reprov (PUT)  : 0 device(s)
    - │ Skipped       : 2 device(s) — already provisioned
    - │ POST task ID  : 0134bb41-7e01-4e26-b2f3-b5d8c9a7e101
    - │ PUT task ID   : N/A
    - │ Progress      : Completed provision of 4 devices
    - │ Error         : none
    - └─────────────────────────────────────────────────────────────────┘

PLAY RECAP *********************************************************************
catalyst_center : ok=27   changed=0   unreachable=0   failed=0   skipped=4
```

---

## Playbook Ordering Dependency

This playbook sits at position **08** in the automation chain.  It must run **after** stage 07 (network profile creation and site assignment) and **before** stage 09 (composite Day-N template deployment).

```
  01 Site Hierarchy
       │
  02 Settings
       │
  03 Credentials
       │
  04 Device Discovery
       │
  05 Assign to Site
       │
  06 Templates (GitHub sync)
       │
  07 Network Profile
       │
  08 Provision Devices  ◄── YOU ARE HERE
       │
  09 Composite Deployment
       │
  10 Backup Configs
```

[`playbooks/00_site_deploy.yml`](../playbooks/00_site_deploy.yml) runs stages 01–09 in this order; stage 10 runs separately.

> **Why after Network Profile?**  
> The Network Profile (stage 07) associates Day-N templates with a site.  When CatC provisions a device in stage 08, it reads the network profile attached to the site and registers the device's template associations.  Running 08 before 07 means devices are provisioned without template bindings — you would need to re-provision them after creating the profile.

---

## Troubleshooting

| Symptom | Likely Cause | Resolution |
|---------|-------------|------------|
| `Site 'Global/…' was not found in Catalyst Center` | Site hierarchy path doesn't match exactly what's in CatC | Run stage 01 first; verify path with `GET /dna/intent/api/v1/site` |
| `Device with management IP '…' was not found` | Device is not yet discovered or managed | Run stage 04 (Device Discovery) first; verify in CatC inventory |
| `No taskId returned from provisionDevices POST` (or `PUT`) | API returned HTTP 4xx — bad payload or device state | Read the HTTP status and response body in the assert failure message |
| Summary shows `Status : TIMEOUT — task still running after polling stopped`; the play fails with `A task was still running after 36 polls every 5 s` | CatC provisioning is taking longer than 3 minutes | Check the task in Catalyst Center; increase `task_poll_retries` (role default `36`; override in `inventory.yml` or with `-e task_poll_retries=72` for 6 minutes) |
| `isError: true` with `failureReason: Device is in error state` | Device lost connectivity during provisioning | Verify device reachability; check CatC device health; re-run with `force_reprovision=true` |
| `isError: true` with `failureReason: Site not enabled for SDA` | Target site is not configured as a fabric site | Ensure the site was added to SDA fabric before running; stage 01 creates the hierarchy but SDA fabric enablement may be separate |
| All devices show as SKIPPED even after config changes | `force_reprovision=false` and devices are already in provisioned state | Pass `-e force_reprovision=true` to re-trigger provisioning |
| `ansible-vault: Decryption failed` | Wrong vault password | Verify `~/.vault_pass` contains the correct password |
| `HTTP 401 Unauthorized` from CatC auth token call | Wrong credentials in `group_vars/all/vault.yml` | Correct `catc_username` / `catc_password` with `ansible-vault edit group_vars/all/vault.yml` (`dnac_username` / `dnac_password` are derived from them) |
| `HTTP 403 Forbidden` on provisioning API | CatC user lacks Network-Admin or Super-Admin role | Grant correct CatC role to the API user |
