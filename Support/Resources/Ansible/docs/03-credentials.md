# 03 — Cisco Catalyst Center: Device Credentials Automation

> **Playbook:** [`playbooks/03_credentials.yml`](../playbooks/03_credentials.yml)  
> **Role:** [`roles/device_credentials/`](../roles/device_credentials/) — `tasks/main.yml`, included `tasks/netconf_create_or_update.yml` and `tasks/netconf_delete.yml`  
> **Shared role:** [`roles/catc_common/`](../roles/catc_common/) — loads and validates `settings.json`  
> **Modules:** `cisco.dnac.device_credential_workflow_manager`, `cisco.dnac.global_credential_info`, `cisco.dnac.global_credential_delete`, `ansible.builtin.uri` (NETCONF create/update REST calls)  
> **Minimum Catalyst Center version:** 2.3.7.6  
> **Minimum Ansible version:** 2.15  
> **Authors:** Igor Manassypov — Systems Engineer (imanassy@cisco.com)  
> **Copyright © 2024–2026 Cisco Systems, Inc. All rights reserved.**

---

## Table of Contents

1. [Overview](#overview)
   - [Logical Flow](#logical-flow)
2. [Prerequisites](#prerequisites)
3. [Directory Structure](#directory-structure)
4. [Installation](#installation)
5. [Configuration](#configuration)
   - [Inventory](#inventory)
   - [Vault (Credentials)](#vault-credentials)
6. [Input Data Structure — `settings.json`](#input-data-structure--settingsjson)
   - [Top-Level Schema](#top-level-schema)
   - [Field Reference — `device_credentials`](#field-reference--device_credentials)
   - [Field Reference — `assign_credentials`](#field-reference--assign_credentials)
   - [Full Example](#full-example)
7. [Playbook Walkthrough — Step by Step](#playbook-walkthrough--step-by-step)
   - [Step 1: Load and Validate Input Data](#step-1-load-and-validate-input-data)
   - [Step 2: Build Workflow Manager Config](#step-2-build-workflow-manager-config)
   - [Step 3: Build NETCONF List](#step-3-build-netconf-list)
   - [Phase A: Manage CLI and SNMP Credentials](#phase-a-manage-cli-and-snmp-credentials)
   - [Phase B: Create / Update NETCONF Credentials](#phase-b-create--update-netconf-credentials)
   - [Phase C: Delete NETCONF Credentials](#phase-c-delete-netconf-credentials)
8. [Data Transformation Reference](#data-transformation-reference)
9. [Running the Playbook](#running-the-playbook)
10. [Debug Mode](#debug-mode)
11. [Expected Output](#expected-output)
12. [Playbook Ordering Dependency](#playbook-ordering-dependency)
13. [Troubleshooting](#troubleshooting)

---

## Overview

This playbook automates the creation, update, deletion, and site assignment of **device credentials** in Cisco Catalyst Center. Credentials are the authentication material (CLI username/password, SNMP community strings, NETCONF port) that CatC uses when connecting to managed network devices.

The playbook is data-driven and reads `settings.json` (the single source of truth). Each project entry may declare `device_credentials` (what credentials to create) and `assign_credentials` (which credentials to assign and to which sites). The CLI and SNMP credentials of every entry are sent in a single `device_credential_workflow_manager` call, which matches existing credentials by `description`; NETCONF credentials are de-duplicated by `description` before they are processed.

> **Why `device_credential_workflow_manager`?**  
> `cisco.dnac.device_credential_workflow_manager` (introduced in collection 6.7.0) is the recommended high-level module for managing CLI and SNMP v2c credentials. It handles idempotency internally — querying existing credentials, creating missing ones, updating changed ones, and assigning them to sites in a single call — eliminating the need for external UUID maps, create-vs-update splits, and separate site-resolution steps. NETCONF credential create/update is handled separately via direct REST (`ansible.builtin.uri`) plus `global_credential_info` and `global_credential_delete` in the same include_tasks pattern used in stage 01.

### What it does

| Action | Mechanism |
|--------|----------|
| Loads and validates input JSON | `lookup('file', path) \| from_json` + `assert` |
| Builds workflow manager config | Jinja2 `namespace` loop → `wfm_config` list |
| Creates CLI credentials | `device_credential_workflow_manager` state=merged (idempotent) |
| Updates CLI credentials | `device_credential_workflow_manager` state=merged (idempotent) |
| Deletes CLI credentials | `device_credential_workflow_manager` state=deleted |
| Creates SNMP v2c read/write credentials | `device_credential_workflow_manager` state=merged (idempotent) |
| Updates SNMP v2c credentials | `device_credential_workflow_manager` state=merged (idempotent) |
| Deletes SNMP v2c credentials | `device_credential_workflow_manager` state=deleted |
| Assigns credentials to sites | `device_credential_workflow_manager` `assign_credentials_to_site` |
| Queries existing NETCONF credentials | `global_credential_info` (credentialSubType: NETCONF) |
| Gets a token for the NETCONF REST calls | `ansible.builtin.uri` → `POST /dna/system/api/v1/auth/token` (`no_log`) |
| Creates NETCONF credentials | `ansible.builtin.uri` → `POST /dna/intent/api/v1/global-credential/netconf` |
| Updates NETCONF credentials | `ansible.builtin.uri` → `PUT /dna/intent/api/v1/global-credential/netconf` |
| Deletes NETCONF credentials | `global_credential_delete` (globalCredentialId) |

## API Endpoints and Modules Summary

### Modules Summary

| Collection | Module | Purpose in this playbook | Module Docs |
|---|---|---|---|
| cisco.dnac | device_credential_workflow_manager | Idempotent create/update/delete/assign for CLI and SNMP credentials | cisco.dnac 6.48.2: [device_credential_workflow_manager](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/device_credential_workflow_manager/) |
| cisco.dnac | global_credential_info | Read existing NETCONF global credentials for UUID matching | cisco.dnac 6.48.2: [global_credential_info](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/global_credential_info/) |
| ansible.builtin | uri | Execute NETCONF create/update REST operations and poll async task status | ansible-core: [uri](https://docs.ansible.com/ansible/latest/collections/ansible/builtin/uri_module.html) |
| cisco.dnac | global_credential_delete | Delete NETCONF credentials by globalCredentialId | cisco.dnac 6.48.2: [global_credential_delete](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/global_credential_delete/) |

### Endpoint Summary by Phase

| Phase | HTTP | Endpoint | Why it is used | API Docs |
|---|---|---|---|---|
| Module auth | POST | /dna/system/api/v1/auth/token | Session token flow handled by cisco.dnac modules; Phase B also calls it with `ansible.builtin.uri` to get the `X-Auth-Token` for the NETCONF REST calls | CatC 2.3.7.9: [Authentication](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/authentication) |
| CLI/SNMP workflow manager | module-managed | /dna/intent/api/v2/global-credential and related workflow endpoints | High-level idempotent credential operations and site assignment | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| NETCONF lookup | GET | /dna/intent/api/v1/global-credential?credentialSubType=NETCONF | Build name/port to UUID map for update/delete decisions | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| NETCONF create/update | POST, PUT | /dna/intent/api/v1/global-credential/netconf | Manage NETCONF credential lifecycle | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| NETCONF task poll | GET | /api/v1/task/{taskId} | Wait for the create/update task to finish and read `isError` / `failureReason` | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| NETCONF delete | DELETE | /dna/intent/api/v1/global-credential/{globalCredentialId} | Remove NETCONF credentials selected for deletion | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |

### Notes

- CLI and SNMP are intentionally handled by workflow manager for idempotency and assignment behavior.
- NETCONF is handled separately because workflow manager does not cover NETCONF credential lifecycle.


### Logical Flow

The diagram below shows every decision point and state transition from startup to completion:

![Logical Flow](diagrams/03-credentials-logical-flow.png)

> Source: [`diagrams/03-credentials-logical-flow.drawio`](diagrams/03-credentials-logical-flow.drawio). Edit it in draw.io, then re-export the PNG from `docs/`: `drawio --export --format png --scale 2 --border 0 --output diagrams/03-credentials-logical-flow.png diagrams/03-credentials-logical-flow.drawio`

---

## Prerequisites

| Requirement | Version / Notes |
|-------------|----------------|
| Ansible | >= 2.15 |
| Python | >= 3.9 |
| `catalystcentersdk` | >= 2.3.7.9 |
| `cisco.dnac` collection | >= 6.7.0 (installed: 6.48.2) |
| `dnacentersdk` | >= 2.11.0 (installed: 2.11.2) |
| `ansible.utils` collection | >= 2.11.0 (required by action plugins) |
| Cisco Catalyst Center | >= 2.3.7.6 |
| Site hierarchy | Must exist before assigning credentials to sites — run stage **01** first |

> **Note:** `cisco.dnac` modules do not support `check_mode`. The `Display CLI/SNMP credentials to be processed` and `Display NETCONF credentials to be processed` tasks show how many CLI/SNMP credential groups and which NETCONF credentials a run will process.

> **Collection note:** `cisco.dnac >= 6.7.0` uses `dnac_*` parameter names (`dnac_host`, `dnac_port`, `dnac_username`, `dnac_password`, `dnac_verify`, `dnac_version`, `dnac_debug`) and the `dnac_response` response key. It requires `dnacentersdk >= 2.11.0` (installed: 2.11.2). `device_credential_workflow_manager` was introduced in collection version 6.7.0.
>
> **Deprecation notice:** `cisco.dnac` will be retired at v7.0.0 in favour of `cisco.catalystcenter`. No action is needed for the current lab; update `requirements.yml` and module FQCNs when migrating.

---

## Directory Structure

Stage 03 files inside the shared Ansible project:

```
Support/Resources/Ansible/
├── ansible.cfg                       # Shared: inventory, roles_path, vault_password_file=~/.vault_pass, deprecation_warnings suppressed
├── inventory.yml                     # Shared: CatC connection (catc_*) + default input path
├── requirements.txt                  # Shared Python pip dependencies
├── requirements.yml                  # Shared Ansible Galaxy collection dependencies
├── group_vars/
│   └── all/
│       ├── vault.yml                 # Shared Ansible Vault encrypted CatC credentials (git-ignored)
│       └── vault.yml.example         # Plain-text credential template
├── playbooks/
│   └── 03_credentials.yml            # Playbook: module_defaults + roles
├── roles/
│   ├── catc_common/                  # Shared: resolve, load and validate settings.json (Step 1)
│   │   └── tasks/
│   │       ├── main.yml
│   │       └── load_settings.yml
│   └── device_credentials/
│       └── tasks/
│           ├── main.yml                      # Steps 2–3, Phases A–C
│           ├── netconf_create_or_update.yml  # Phase B: per-NETCONF-credential create/update (include_tasks)
│           └── netconf_delete.yml            # Phase C: per-NETCONF-credential delete (include_tasks)
└── docs/
    ├── 03-credentials.md             # This file
    └── diagrams/
        ├── 03-credentials-logical-flow.drawio  # draw.io source — edit in draw.io, then re-export the PNG
        └── 03-credentials-logical-flow.png  # Rendered flowchart (referenced by this doc)
```

Links: [ansible.cfg](../ansible.cfg) · [inventory.yml](../inventory.yml) · [vault.yml.example](../group_vars/all/vault.yml.example) · [requirements.txt](../requirements.txt) · [requirements.yml](../requirements.yml) · [03_credentials.yml](../playbooks/03_credentials.yml) · [catc_common/tasks/load_settings.yml](../roles/catc_common/tasks/load_settings.yml) · [device_credentials/tasks/main.yml](../roles/device_credentials/tasks/main.yml) · [netconf_create_or_update.yml](../roles/device_credentials/tasks/netconf_create_or_update.yml) · [netconf_delete.yml](../roles/device_credentials/tasks/netconf_delete.yml)

The playbook uses `settings.json` from the project tree as its **single source of truth**:

```
Projects/
└── BGP_EVPN/               ← default project
    └── Settings/
        └── settings.json   # device_credentials + assign_credentials for every pod
└── TRADITIONAL/
    └── Settings/
        └── settings.json   # alternate project — pass via -e settings_json_path=...
```

---

## Installation

Run every step from the Ansible root:

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
```

### 1. Install Python dependencies

```bash
pip install -r requirements.txt
```

This installs `dnacentersdk>=2.11.0` — the Python SDK used by the `cisco.dnac` collection. `device_credential_workflow_manager` requires `dnacentersdk >= 2.11.0`. The shared file also installs the SDKs used by the other stages.

### 2. Install Ansible collections

```bash
ansible-galaxy collection install -r requirements.yml
```

### 3. Set up the vault password file

`ansible.cfg` reads the vault password from `~/.vault_pass` (`install-ansible.sh` checks that it exists). If it does not exist yet:

```bash
echo 'YourVaultPassword' > ~/.vault_pass
chmod 600 ~/.vault_pass
```

---

## Configuration

### Inventory

**File:** [`inventory.yml`](../inventory.yml) (shared by every playbook; excerpt of host `catalyst_center`)

```yaml
all:
  hosts:
    catalyst_center:
      ansible_host: localhost
      ansible_connection: local
      ansible_python_interpreter: "{{ ansible_playbook_python }}"

      # Catalyst Center connection
      catc_host:    198.18.129.100
      catc_port:    443
      catc_version: "2.3.7.9"
      catc_verify:  false
      catc_debug:   false

      # Input file path (relative to Support/Resources/Ansible, or absolute) — single source of truth
      settings_json_path: "../../../Projects/BGP_EVPN/Settings/settings.json"
```

| Variable | Purpose |
|----------|---------|
| `catc_host` | CatC hostname or IP |
| `catc_port` | API port (default 443) |
| `catc_version` | SDK version string — must be ≤ appliance version |
| `catc_verify` | SSL certificate verification (`false` for self-signed certs) |
| `catc_debug` | Enable verbose `dnacentersdk` tracing and `config_verify` (see [Debug Mode](#debug-mode)) |
| `settings_json_path` | Path to `settings.json` (single source of truth) — absolute, or relative to `Support/Resources/Ansible`; resolved by the `catc_common` role |

[`playbooks/03_credentials.yml`](../playbooks/03_credentials.yml) maps these `catc_*` values (and `catc_username` / `catc_password` from the vault) onto the `dnac_*` module parameters in its `module_defaults` block.

### Vault (Credentials)

All playbooks share one vault, `group_vars/all/vault.yml`, which Ansible loads automatically. Set it up once (skip this if you already created it for another stage):

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
cp group_vars/all/vault.yml.example group_vars/all/vault.yml
# edit the placeholder values
ansible-vault encrypt group_vars/all/vault.yml
head -1 group_vars/all/vault.yml   # Expect: $ANSIBLE_VAULT;1.1;AES256
```

Keys used by this stage (from [`group_vars/all/vault.yml.example`](../group_vars/all/vault.yml.example)):

```yaml
catc_username: "admin"
catc_password: "your_catc_password_here"
```

---

## Input Data Structure — `settings.json`

### Top-Level Schema

```json
{
  "project": [
    {
      "HierarchyArea":  "...",
      "HierarchyBldg":  "...",
      "HierarchyFloor": "...",
      "device_credentials": { ... },
      "assign_credentials": { ... }
    }
  ]
}
```

The `project` array contains one entry per site pod. Each entry may optionally carry `device_credentials` and/or `assign_credentials`. All other keys (`network_settings`, `network_profile`, template arrays) are ignored by this playbook.

Multiple entries may declare the same credential set (same `description`). Step 2 does not de-duplicate them: each entry becomes its own `wfm_config` item, and `device_credential_workflow_manager` matches existing credentials by `description`. Only NETCONF credentials are de-duplicated (Step 3, first occurrence of a `description` wins). Assignment entries (`assign_credentials`) stay with their own entry because each targets a distinct site.

### Field Reference — `device_credentials`

Each credential type holds **one object** per project entry, not a list. Step 2 wraps each CLI and SNMP object in a one-item list for the module, and Step 3 reads the single `netconf_credential` object.

| Field | Type | Description |
|-------|------|-------------|
| `cli_credential` | object | The CLI credential to create. |
| `cli_credential.description` | string | Human-readable label for the credential. Used to match existing credentials. |
| `cli_credential.username` | string | SSH/Telnet username. Combined with `description` for idempotency matching. |
| `cli_credential.password` | string | SSH/Telnet password. |
| `cli_credential.enable_password` | string | Enable / privileged EXEC password. Defaults to `""` if omitted. |
| `snmp_v2c_read` | object | The SNMP v2c read-only community. |
| `snmp_v2c_read.description` | string | Human-readable label. Used for idempotency matching. |
| `snmp_v2c_read.read_community` | string | SNMP read community string. |
| `snmp_v2c_write` | object | The SNMP v2c read-write community. |
| `snmp_v2c_write.description` | string | Human-readable label. Used for idempotency matching. |
| `snmp_v2c_write.write_community` | string | SNMP write community string. |
| `netconf_credential` | object | The NETCONF credential. Handled separately from other types. |
| `netconf_credential.description` | string | Human-readable label. De-duplicates `netconf_list`; Phase B renames the credential on its port to this value, and Phase C finds the UUID to delete by it. |
| `netconf_credential.netconf_port` | string | NETCONF TCP port (typically `"830"`). Phase B's idempotency key: Catalyst Center allows one NETCONF credential per port. |

### Field Reference — `assign_credentials`

| Field | Type | Description |
|-------|------|-------------|
| `site_name` | array of strings | List of full site hierarchy paths to assign credentials to. Paths must already exist in CatC (run stage 01 first). |
| `cli_credential` | object | Identifies which CLI credential to assign — `{description, username}`. |
| `cli_credential.description` | string | Must match an existing CLI credential `description`. |
| `cli_credential.username` | string | Must match the `username` of the identified CLI credential. |
| `snmp_v2c_read` | object | Identifies which SNMP read credential to assign — `{description}`. |
| `snmp_v2c_read.description` | string | Must match an existing `snmp_v2c_read` credential `description`. |
| `snmp_v2c_write` | object | Identifies which SNMP write credential to assign — `{description}`. |
| `snmp_v2c_write.description` | string | Must match an existing `snmp_v2c_write` credential `description`. |

> **Note:** NETCONF credentials are created globally in CatC but are not directly assignable to individual sites through the `assign_credentials` block. NETCONF assignment happens automatically when CatC uses the credential during device discovery. Only CLI and SNMP types appear in `assign_credentials`.

### Full Example

```json
{
  "project": [
    {
      "HierarchyArea":  "POD 0",
      "HierarchyBldg":  "Building P0",
      "HierarchyFloor": "Floor 1",
      "HierarchyParent": "Global/PODS",
      "device_credentials": {
        "cli_credential": {
          "description": "CLI-net-admin",
          "username": "net-admin",
          "password": "cisco",
          "enable_password": "cisco"
        },
        "snmp_v2c_read": {
          "description": "RO",
          "read_community": "RO"
        },
        "snmp_v2c_write": {
          "description": "RW",
          "write_community": "RO"
        },
        "netconf_credential": {
          "description": "NETCONF-netadmin",
          "netconf_port": "830"
        }
      },
      "assign_credentials": {
        "site_name": ["Global/PODS/POD 0/Building P0"],
        "cli_credential": {
          "description": "CLI-net-admin",
          "username": "net-admin"
        },
        "snmp_v2c_read":  { "description": "RO" },
        "snmp_v2c_write": { "description": "RW" }
      }
    }
  ]
}
```

---

## Playbook Walkthrough — Step by Step

### Step 1: Load and Validate Input Data

The shared `catc_common` role ([`roles/catc_common/tasks/load_settings.yml`](../roles/catc_common/tasks/load_settings.yml)) runs before the `device_credentials` role. An `assert` task first checks that `settings_json_path` is set to a non-empty string. The role then resolves it to an absolute path (relative paths are expanded from the inventory folder, `Support/Resources/Ansible`). `lookup('file', catc_common_settings_path) | from_json` reads and parses the JSON in one step. A second `assert` task validates that the `project` key is present and non-empty before any processing begins.

### Step 2: Build Workflow Manager Config

**Purpose:** Translate `settings_data.project` into `wfm_config` — the `config` list consumed by `device_credential_workflow_manager`. One config entry is produced per project item.

Each entry may contain:

| Key | When present | Contents |
|-----|-------------|----------|
| `global_credential_details` | Always (if any credentials defined) | `cli_credential`, `snmp_v2c_read`, `snmp_v2c_write`, each the `settings.json` object wrapped in a one-item list |
| `assign_credentials_to_site` | state=merged only, if `assign_credentials.site_name` non-empty | `site_name` list + credential identity refs |

An entry with neither key is left out of `wfm_config`.

Field names in `settings.json` are already snake_case and match the module parameter names directly — no camelCase translation required (unlike the old `global_credential_v2` stack).

For `state=deleted`, `assign_credentials_to_site` is omitted so the module receives only credential identifiers (description) and performs deletion without attempting site writes.

**Example — resulting `wfm_config` (the one-entry [Full Example](#full-example) above):**

```yaml
wfm_config:
  - global_credential_details:
      cli_credential:
        - description: "CLI-net-admin"
          username: "net-admin"
          password: "cisco"
          enable_password: "cisco"
      snmp_v2c_read:
        - description: "RO"
          read_community: "RO"
      snmp_v2c_write:
        - description: "RW"
          write_community: "RO"
    assign_credentials_to_site:
      site_name:
        - "Global/PODS/POD 0/Building P0"
      cli_credential:
        description: "CLI-net-admin"
        username: "net-admin"
      snmp_v2c_read:
        description: "RO"
      snmp_v2c_write:
        description: "RW"
```

### Step 3: Build NETCONF List

**Purpose:** Extract the `netconf_credential` object of every `project[]` entry into a flat de-duplicated list.

`device_credential_workflow_manager` does not support the NETCONF credential type. A separate `netconf_list` is therefore built so Phase B can create and update NETCONF credentials through direct REST calls (`ansible.builtin.uri`) and Phase C can delete them with `global_credential_delete`. When `netconf_list` is empty, Phases B and C are skipped.

De-duplication uses a `namespace(seen=[])` accumulator on `description` — first-seen wins. `netconf_port` is converted to a string.

**Example — `netconf_list`:**

```yaml
netconf_list:
  - description:   "NETCONF-netadmin"
    netconf_port:  "830"
```

### Phase A: Manage CLI and SNMP Credentials

**Purpose:** Create, update, or delete all CLI and SNMP v2c r/w credentials and assign them to sites. Handled entirely by a single `cisco.dnac.device_credential_workflow_manager` call.

The module is idempotent: it internally queries existing credentials, creates missing ones, updates changed ones, and assigns them to the specified sites. No external UUID mapping or create-vs-update splitting is needed.

`config_verify: true` is passed when `catc_debug=true`, causing the module to re-query CatC after applying changes and emit a diff. The task is skipped when `wfm_config` is empty.

**State = merged:**
- `wfm_config` contains both `global_credential_details` and `assign_credentials_to_site`
- API calls issued internally: `POST/PUT /dna/intent/api/v2/global-credential`, `PUT /dna/intent/api/v1/sites/{id}/deviceCredentials`

**State = deleted:**
- `wfm_config` contains only `global_credential_details` (assign block omitted by Step 2)
- API call issued internally: `DELETE /dna/intent/api/v2/global-credential/{id}` matched by description

> **Dependency:** Site assignment requires each `site_name` path to already exist in CatC. Run stage **01** (site hierarchy) before running this playbook when site assignment is needed.

### Phase B: Create / Update NETCONF Credentials

**Purpose:** Create or update each NETCONF credential from `netconf_list`. Only executes when `state == merged` and `netconf_list` is not empty.

**Step-by-step:**

1. **Query existing NETCONF credentials** — `cisco.dnac.global_credential_info` with `credentialSubType: NETCONF`. Response key is `dnac_response`.
2. **Build `netconf_port_map`** — a dict of `{port: {id, description}}` from the response, printed by `Phase B — netconf_port_map | existing N`. It is keyed by port, not description, because Catalyst Center allows only one NETCONF credential per port (the port may already be in use under another name, such as the factory `defaultNetConfPort`).
3. **Get an API token** — `ansible.builtin.uri` `POST /dna/system/api/v1/auth/token`; the token is stored in `_catc_token` for the REST calls in the next step. Both tasks use `no_log: true`.
4. **Loop via `include_tasks`** — `roles/device_credentials/tasks/netconf_create_or_update.yml` is called once per entry in `netconf_list` using `include_tasks` instead of a plain `loop`.

> **Why `include_tasks` instead of `loop`?** `set_fact` inside `include_tasks` takes effect **immediately** (before the next iteration starts). Inside a plain `loop`, `set_fact` only takes effect after the **entire loop** completes. Using `include_tasks` means that after a new NETCONF credential is created and added to `netconf_port_map` under its port, the very next iteration has an up-to-date map. This mirrors the `include_tasks` rationale in stage 01's `roles/site_hierarchy/tasks/create_or_update_site.yml`.

**Per-item logic inside `roles/device_credentials/tasks/netconf_create_or_update.yml`:**

```
netconf_config = {description: "NETCONF-netadmin", netconf_port: "830"}

1. _nc_exists     = "830" in netconf_port_map                    → False (first run)
   _nc_id         = netconf_port_map["830"].id           (or "")
   _nc_desc_match = netconf_port_map["830"].description == "NETCONF-netadmin"

   if NOT exists (CREATE):
     POST /dna/intent/api/v1/global-credential/netconf          ← ansible.builtin.uri, X-Auth-Token
       body: [{description: "NETCONF-netadmin", netconfPort: "830"}]   → HTTP 202 + task URL
     Poll GET /api/v1/task/{taskId} every 5 s, up to 12 times, until isError is present
     assert: isError is false   (otherwise the play stops with the failureReason)
     Re-query credentialSubType: NETCONF
     Scan response by description → find UUID
     netconf_port_map["830"] = {id: new_uuid, description: "NETCONF-netadmin"}  ← visible to next iteration

   if EXISTS and the description differs (UPDATE = rename):
     PUT /dna/intent/api/v1/global-credential/netconf           ← ansible.builtin.uri, X-Auth-Token
       body: {id, description, netconfPort}                     → HTTP 202 + task URL
     Poll the task and assert, as for CREATE

   if EXISTS and the description matches:
     skip — "NETCONF | Already up-to-date"
```

**Note on CREATE vs UPDATE request bodies:**

| Operation | Method | Body |
|-----------|--------|------|
| CREATE | `POST` | list: `[{description, netconfPort}]` |
| UPDATE | `PUT` | object: `{id, description, netconfPort}` |

Both calls return HTTP 202 with an async task. The role uses `ansible.builtin.uri` instead of the `cisco.dnac.netconf_credential` module, which mishandles the 202 response; the poll and `assert` tasks confirm the result, so no errors are ignored.

### Phase C: Delete NETCONF Credentials

**Purpose:** Delete each NETCONF credential listed in `netconf_list`. Only executes when `state == deleted` and `netconf_list` is not empty.

Phase A's `device_credential_workflow_manager state=deleted` handles CLI and SNMP v2c deletion, but not NETCONF. Phase C covers that gap using `cisco.dnac.global_credential_delete`.

1. Re-query NETCONF credentials (`global_credential_info`) and build `netconf_id_map`, a dict of `{description: UUID}`. Unlike Phase B's `netconf_port_map`, it is keyed by description.
2. Loop via `include_tasks: netconf_delete.yml` (`roles/device_credentials/tasks/`) — per entry in `netconf_list`.
3. Inside `roles/device_credentials/tasks/netconf_delete.yml`: if the description is found in `netconf_id_map`, issue `DELETE /dna/intent/api/v1/global-credential/{globalCredentialId}`. If not found, skip silently.

> **Warning:** Deleting credentials still assigned to managed devices or sites will interrupt device management in Catalyst Center. Confirm all devices are decommissioned or credential assignments are removed before running with `state=deleted`.

---

## Data Transformation Reference

```
settings.json
└── project[]
    └── [n].device_credentials + assign_credentials
              │
              ▼ Step 2 — set_fact (namespace loop)
    wfm_config = [
      {
        global_credential_details: {
          cli_credential:   [{description, username, password, enable_password}],
          snmp_v2c_read:    [{description, read_community}],
          snmp_v2c_write:   [{description, write_community}]
        },
        assign_credentials_to_site: {            ← omitted when state=deleted
          cli_credential:  {description, username},
          snmp_v2c_read:   {description},
          snmp_v2c_write:  {description},
          site_name:       ["Global/..."]
        }
      }
    ]
              │
              ▼ Step 3 — set_fact (separate namespace de-dup loop)
    netconf_list = [
      {description: "NETCONF-netadmin", netconf_port: "830"}
    ]
              │
              ▼ Phase A — device_credential_workflow_manager (state=merged or deleted)
    state=merged:
      POST /dna/intent/api/v2/global-credential          ← create new credentials
      PUT  /dna/intent/api/v2/global-credential          ← update existing credentials
      PUT  /dna/intent/api/v1/sites/{id}/deviceCredentials  ← assignment

    state=deleted:
      DELETE /dna/intent/api/v2/global-credential/{id}   ← matched by description
              │
              ▼ Phase B (merged) / Phase C (deleted) — NETCONF

    Phase B (merged):
      GET  /dna/intent/api/v1/global-credential?credentialSubType=NETCONF
      → netconf_port_map = { "830": {id: "uuid-...", description: "..."}, ... }
      POST /dna/system/api/v1/auth/token  → _catc_token (no_log)
      per entry via include_tasks:
        port NOT in map → POST /dna/intent/api/v1/global-credential/netconf  (body: list)
                        → poll GET /api/v1/task/{taskId} until isError is set; assert no error
                        → re-GET to resolve UUID
                        → netconf_port_map[port] = {id, description}   ← visible to next iter
        port in map, other description → PUT /dna/intent/api/v1/global-credential/netconf  (id + fields)
                                       → poll and assert, as for POST
        port in map, same description  → skip

    Phase C (deleted):
      GET  /dna/intent/api/v1/global-credential?credentialSubType=NETCONF
      → netconf_id_map = { ... }
      per entry via include_tasks:
        EXISTS     → DELETE /dna/intent/api/v1/global-credential/{globalCredentialId}
        NOT exists → skip silently
```

**Before — `settings.json` entry (`device_credentials` + `assign_credentials`):**

```json
{
  "device_credentials": {
    "cli_credential":     { "description": "CLI-net-admin", "username": "net-admin", "password": "cisco", "enable_password": "cisco" },
    "snmp_v2c_read":      { "description": "RO", "read_community": "RO" },
    "snmp_v2c_write":     { "description": "RW", "write_community": "RO" },
    "netconf_credential": { "description": "NETCONF-netadmin", "netconf_port": "830" }
  },
  "assign_credentials": {
    "site_name":      ["Global/PODS/POD 0/Building P0"],
    "cli_credential": { "description": "CLI-net-admin", "username": "net-admin" },
    "snmp_v2c_read":  { "description": "RO" },
    "snmp_v2c_write": { "description": "RW" }
  }
}
```

> `netconf_credential` is extracted separately — `device_credential_workflow_manager` does **not** support NETCONF. It is processed in dedicated loops instead: Phase B with raw `uri` calls, Phase C with `global_credential_delete`.

**After — `wfm_config[0]`** (submitted to `device_credential_workflow_manager`):

```json
{
  "global_credential_details": {
    "cli_credential":  [{ "description": "CLI-net-admin", "username": "net-admin", "password": "cisco", "enable_password": "cisco" }],
    "snmp_v2c_read":   [{ "description": "RO", "read_community": "RO" }],
    "snmp_v2c_write":  [{ "description": "RW", "write_community": "RO" }]
  },
  "assign_credentials_to_site": {
    "site_name":      ["Global/PODS/POD 0/Building P0"],
    "cli_credential": { "description": "CLI-net-admin", "username": "net-admin" },
    "snmp_v2c_read":  { "description": "RO" },
    "snmp_v2c_write": { "description": "RW" }
  }
}
```

**After — `netconf_list`** (handled separately in Phase B/C):

```json
[{ "description": "NETCONF-netadmin", "netconf_port": "830" }]
```

`wfm_config` is not de-duplicated: each `project[]` entry with credentials or an assignment becomes one item, and `device_credential_workflow_manager` matches existing credentials by `description`. Only `netconf_list` is de-duplicated, by `description` (first occurrence wins).

---

## Running the Playbook

Run every command from the Ansible root. `ansible.cfg` supplies the inventory and the vault password file.

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
```

### Create / update credentials (default)

```bash
ansible-playbook playbooks/03_credentials.yml
```

### Use the TRADITIONAL project settings

The relative path is resolved from `Support/Resources/Ansible`.

```bash
ansible-playbook playbooks/03_credentials.yml \
  -e settings_json_path=../../../Projects/TRADITIONAL/Settings/settings.json
```

### Override the input path at runtime

```bash
ansible-playbook playbooks/03_credentials.yml \
  -e settings_json_path=/absolute/path/to/settings.json
```

### Delete all credentials listed in settings.json

```bash
ansible-playbook playbooks/03_credentials.yml \
  -e state=deleted
```

> **Warning:** Deletion will fail or silently leave orphan assignments if credentials are still in use by discovered devices. Decommission devices (stage 04 with `state=deleted`) before deleting credentials.

### Enable verbose debug output

```bash
ansible-playbook playbooks/03_credentials.yml \
  -e catc_debug=true
```

> **Note:** `cisco.dnac` modules do **not** support `--check` mode. The `Display CLI/SNMP credentials to be processed` and `Display NETCONF credentials to be processed` task output shows what a run will process.

---

## Debug Mode

```bash
ansible-playbook playbooks/03_credentials.yml -e catc_debug=true
```

Setting `catc_debug=true` enables two things simultaneously:

1. **Verbose SDK HTTP tracing** — every `dnacentersdk` API request (URL, method, headers) and response is printed to stderr alongside the normal Ansible output.
2. **`config_verify: true`** — `device_credential_workflow_manager` re-queries CatC after applying changes and emits a diff (see [Phase A](#phase-a-manage-cli-and-snmp-credentials)).

Stage 03 has no debug tasks of its own.

> **Note:** The `-e catc_debug=true` CLI flag passes a string; the role applies `| bool` before passing it to `config_verify`.

---

## Expected Output

```
TASK [catc_common : Validate that project key exists in settings data] *********
ok: [catalyst_center] => { "msg": "Settings data loaded — 1 entries found." }

TASK [device_credentials : Phase A — Manage CLI+SNMP credentials (state=merged)] ***
changed: [catalyst_center]

TASK [device_credentials : Phase B — netconf_port_map | existing 0] **************
ok: [catalyst_center] => { "msg": {} }

TASK [device_credentials : Phase B — Create/update NETCONF credentials | total 1] ***
included: .../Support/Resources/Ansible/roles/device_credentials/tasks/netconf_create_or_update.yml for catalyst_center => (item=NETCONF-netadmin)

TASK [device_credentials : NETCONF | CREATE | NETCONF-netadmin (port 830)] ***************
ok: [catalyst_center]

TASK [device_credentials : NETCONF | Poll CREATE task  | NETCONF-netadmin] *****
ok: [catalyst_center]

TASK [device_credentials : NETCONF | Assert CREATE succeeded  | NETCONF-netadmin] ***
ok: [catalyst_center] => { "msg": "NETCONF credential 'NETCONF-netadmin' created." }

TASK [device_credentials : NETCONF | Resolve new UUID  | NETCONF-netadmin] *****
ok: [catalyst_center]

TASK [device_credentials : Device credentials provisioning complete] ***********
ok: [catalyst_center] => {
    "msg": "Successfully provisioned 1 CLI/SNMP credential group(s) and 1 NETCONF credential(s)."
}

PLAY RECAP *********************************************************************
catalyst_center : ok=22  changed=1  unreachable=0  failed=0  skipped=7
```

On subsequent runs, `device_credential_workflow_manager` detects existing credentials and returns `changed=false`. The NETCONF path finds the port in `netconf_port_map` with the same description and skips it (`NETCONF | Already up-to-date`); it sends a PUT (rename) only when the stored description differs.

---

## Playbook Ordering Dependency

This playbook (stage 03) depends on the site hierarchy being in place before credential assignment can succeed. The recommended execution order is:

```
01 — Site Hierarchy
        │
        ▼
02 — Network Settings
        │
        ▼
03 — Device Credentials  ◄── this playbook
        │
        ▼
04 — Device Discovery
        │
        ▼
05 — Assign to Site
```

[`playbooks/00_site_deploy.yml`](../playbooks/00_site_deploy.yml) runs stages 01–09 in this order (`ansible-playbook playbooks/00_site_deploy.yml`).

> **01 must run first.** The `assign_credentials_to_site` step in Phase A will fail with an HTTP 400 / site-not-found error if the site hierarchy paths listed in `site_name` do not exist in CatC. Run stage 01 to create the hierarchy, or remove `assign_credentials` from `settings.json` if you want to define credentials only (without assignment).
>
> When running with `state=deleted`: reverse the order above. Decommission devices (04 / 05 deleted), then delete credentials (03 deleted), then delete settings (02 deleted), then delete hierarchy (01 deleted).

---

## Troubleshooting

| Symptom | Likely Cause | Resolution |
|---------|-------------|------------|
| `Authentication failed` | Wrong credentials in `group_vars/all/vault.yml` | Run `ansible-vault edit group_vars/all/vault.yml` and verify `catc_username`/`catc_password` |
| `HTTP 400` on credential assignment | Site path in `site_name` does not exist in CatC | Run stage 01 (`playbooks/01_site_hierarchy.yml`) first to create the site hierarchy |
| `dnac_host is required` | Wrong parameter names | Verify `module_defaults` uses `dnac_host`/`dnac_port`/`dnac_username`/`dnac_password` NOT `host`/`api_port` |
| `dnac_response` not found | Using old response key | `cisco.dnac` returns `dnac_response` not `catalyst_response` |
| `device_credential_workflow_manager` not found | `cisco.dnac` collection older than 6.7.0 | Run `ansible-galaxy collection install -r requirements.yml` to upgrade to >= 6.7.0 |
| `NETCONF credential create failed for '<description>': ...` (or `update failed`) | The Catalyst Center task finished with `isError: true`; the `NETCONF \| Assert CREATE succeeded` (or `UPDATE`) task stops the play | Read the `failureReason` after the colon, fix the `netconf_credential` entry in `settings.json` and run again |
| `globalCredentialId is required` | Wrong delete param name | `global_credential_delete` uses `globalCredentialId`, not `id` |
| `NETCONF \| Poll CREATE task` (or `Poll UPDATE task`) fails after its retries | The Catalyst Center task did not finish within 12 polls × 5 s | Increase `retries`/`delay` on the poll tasks in `roles/device_credentials/tasks/netconf_create_or_update.yml` |
| `dnacentersdk not installed` | Missing Python SDK | Run `pip install -r requirements.txt` |
| `Collection not found` | `cisco.dnac` not installed | Run `ansible-galaxy collection install -r requirements.yml` |
| `ansible.utils` import error | Missing `ansible.utils` collection | Run `ansible-galaxy collection install ansible.utils` |
| TLS/SSL errors | Self-signed certificate | Set `catc_verify: false` in `inventory.yml` for lab |
| Version mismatch warning | `catc_version` > appliance version | Set `catc_version: "2.3.7.9"` (or lower to match appliance) |
| `project key missing` / assert failure | `settings.json` missing the `project` top-level key | Verify the JSON schema matches the expected structure |
| Credential assigned to wrong site | `site_name` path mismatch | Check exact path in settings.json matches the CatC hierarchy (case-sensitive) |
| `DeprecationWarning: cisco.dnac will be retired` | `cisco.dnac` >= 7.0.0 installed | Migrate to `cisco.catalystcenter` collection; update `module_defaults` and all FQCN prefixes |
