# 04 — Cisco Catalyst Center: Device Discovery Automation

> **Playbook:** [`playbooks/04_device_discovery.yml`](../playbooks/04_device_discovery.yml)  
> **Role:** [`roles/device_discovery/`](../roles/device_discovery/) — `tasks/main.yml`  
> **Shared role:** [`roles/catc_common/`](../roles/catc_common/) — loads and validates `settings.json`  
> **Module:** `cisco.dnac.discovery_workflow_manager`  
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
   - [The `device_list` Field](#the-device_list-field)
   - [Site Path Reconstruction](#site-path-reconstruction)
   - [Full Example](#full-example)
7. [Playbook Walkthrough — Step by Step](#playbook-walkthrough--step-by-step)
   - [Step 1: Load and Validate Input Data](#step-1-load-and-validate-input-data)
   - [Step 2: Build Discovery Config List](#step-2-build-discovery-config-list)
   - [Step 3: Run Device Discovery](#step-3-run-device-discovery)
   - [Step 4: Summary](#step-4-summary)
8. [Discovery Module Parameters Reference](#discovery-module-parameters-reference)
9. [Data Transformation Reference](#data-transformation-reference)
10. [Running the Playbook](#running-the-playbook)
11. [Debug Mode](#debug-mode)
12. [Expected Output](#expected-output)
13. [Troubleshooting](#troubleshooting)

---

## Overview

This playbook automates **device discovery** in Cisco Catalyst Center. It reads the shared `settings.json` file, extracts every project entry that has a `device_list` (a comma-separated list of management IP addresses), and submits one **MULTI RANGE** discovery job per entry to Catalyst Center.

Catalyst Center's discovery engine then attempts to reach each IP using SSH, validates credentials against the configured global credential set (created by stage 03), and adds the reachable devices to the device inventory.

### What it does

| Action | Mechanism |
|--------|-----------|
| Loads and validates input JSON | `catc_common` role: `assert` + `lookup('file', path) \| from_json` |
| Reconstructs site path from split hierarchy fields | Jinja2 conditional — deepest non-null level wins |
| Splits comma-separated IP strings into lists | Jinja2 `split(',')` + `map('trim')` |
| Builds one discovery job config per site entry | `set_fact` with `namespace` |
| Stops if no entry has a `device_list` | `assert` on `discovery_list \| length > 0` |
| Submits one discovery job per entry | `cisco.dnac.discovery_workflow_manager` — `state: merged`, `loop` over `discovery_list` |

## API Endpoints and Modules Summary

### Modules Summary

| Collection | Module | Purpose in this playbook | Module Docs |
|---|---|---|---|
| cisco.dnac | discovery_workflow_manager | Submit one discovery job per site from its list of device IPs (`MULTI RANGE`) | cisco.dnac 6.46.0: [discovery_workflow_manager](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/discovery_workflow_manager/) |

### Endpoint Summary by Phase

| Phase | HTTP | Endpoint | Why it is used | API Docs |
|---|---|---|---|---|
| Discovery operations | module-managed | Discovery API set used internally by discovery_workflow_manager | Create and track discovery jobs without raw uri tasks | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |

### Notes

- This playbook does not call uri directly; all CatC API interaction is encapsulated in the cisco.dnac module.
- Device onboarding results depend on credentials already configured in stage 03.


### Logical Flow

The diagram below shows every decision point and state transition from startup to completion:

![Logical Flow](diagrams/04-device-discovery-logical-flow.png)

> Source: [`diagrams/04-device-discovery-logical-flow.drawio`](diagrams/04-device-discovery-logical-flow.drawio). Edit it in draw.io, then re-export the PNG from `docs/`: `drawio --export --format png --scale 2 --border 0 --output diagrams/04-device-discovery-logical-flow.png diagrams/04-device-discovery-logical-flow.drawio`

### Playbook ordering dependency

This playbook should run **after** [03 — Device Credentials](03-credentials.md). Global credentials must exist in CatC before discovery can reference them by description. Discovery does not assign devices to sites — that is handled by [05 — Assign To Site](05-assign-to-site.md).

```
01 Site Hierarchy  →  02 Settings  →  03 Credentials  →  04 Discovery (this)
                                                                  ↓
                                                         05 Assign to Site
```

[`playbooks/00_site_deploy.yml`](../playbooks/00_site_deploy.yml) runs stages 01–09 in this order.

---

## Prerequisites

| Requirement | Version / Notes |
|-------------|----------------|
| Ansible | >= 2.15 |
| Python | >= 3.9 |
| `dnacentersdk` | >= 2.11.0 |
| `cisco.dnac` collection | 6.46.0 |
| Cisco Catalyst Center | >= 2.3.7.6 |
| Global credentials | Must exist in CatC (run stage 03 first) |

---

## Directory Structure

Stage 04 files inside the shared Ansible project:

```
Support/Resources/Ansible/
├── ansible.cfg                 # Shared: inventory, roles_path, vault_password_file=~/.vault_pass
├── inventory.yml               # Shared: CatC connection (catc_*, derived dnac_*) + input file path
├── requirements.txt            # Shared Python pip dependencies
├── requirements.yml            # Shared Ansible Galaxy collection dependencies
├── group_vars/
│   └── all/
│       ├── vault.yml           # Shared Ansible Vault encrypted credentials (git-ignored)
│       └── vault.yml.example   # Plain-text credential template
├── playbooks/
│   └── 04_device_discovery.yml # Playbook: module_defaults + roles
├── roles/
│   ├── catc_common/            # Shared: resolve, load and validate settings.json (Step 1)
│   │   └── tasks/
│   │       ├── main.yml
│   │       └── load_settings.yml
│   └── device_discovery/
│       └── tasks/
│           └── main.yml        # Steps 2–4
└── docs/
    ├── 04-device-discovery.md  # This file
    └── diagrams/
        ├── 04-device-discovery-logical-flow.drawio  # draw.io source — edit in draw.io, then re-export the PNG
        └── 04-device-discovery-logical-flow.png  # Rendered flowchart (referenced by this doc)
```

Links: [ansible.cfg](../ansible.cfg) · [inventory.yml](../inventory.yml) · [vault.yml.example](../group_vars/all/vault.yml.example) · [requirements.txt](../requirements.txt) · [requirements.yml](../requirements.yml) · [04_device_discovery.yml](../playbooks/04_device_discovery.yml) · [catc_common/tasks/load_settings.yml](../roles/catc_common/tasks/load_settings.yml) · [device_discovery/tasks/main.yml](../roles/device_discovery/tasks/main.yml)

Input data comes from the shared `settings.json`:

```
Projects/
└── BGP_EVPN/
    └── Settings/
        └── settings.json       # Single source of truth — site hierarchy + device list
```

---

## Installation

Run from the Ansible root (one shared requirements file each):

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
pip install -r requirements.txt
ansible-galaxy collection install -r requirements.yml
```

`ansible.cfg` reads the vault password from `~/.vault_pass`. If it does not exist yet:

```bash
echo 'YourVaultPassword' > ~/.vault_pass && chmod 600 ~/.vault_pass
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

      catc_host:    198.18.129.100
      catc_port:    443
      catc_version: "2.3.7.9"
      catc_verify:  false
      catc_debug:   false

      # dnac_* aliases used by stages 04–09. Derived from catc_*; do not edit.
      dnac_host:     "{{ catc_host }}"
      dnac_port:     "{{ catc_port }}"
      dnac_version:  "{{ catc_version }}"
      dnac_verify:   "{{ catc_verify }}"
      dnac_debug:    "{{ catc_debug }}"
      dnac_username: "{{ catc_username }}"
      dnac_password: "{{ catc_password }}"
      dnac_log: true
      dnac_log_level: INFO

      settings_json_path: "../../../Projects/BGP_EVPN/Settings/settings.json"
```

| Variable | Purpose |
|----------|---------|
| `catc_*` | CatC connection settings; edit these, not the `dnac_*` aliases |
| `dnac_*` | Values passed to `cisco.dnac.discovery_workflow_manager` via `module_defaults`; derived from `catc_*` (`dnac_log` / `dnac_log_level` are set directly) |
| `settings_json_path` | Path to the `settings.json` input file — absolute, or relative to `Support/Resources/Ansible`; resolved by the `catc_common` role |

### Vault (Credentials)

All playbooks share one vault, `group_vars/all/vault.yml`, which Ansible loads automatically. Set it up once (skip this if you already created it for another stage):

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
cp group_vars/all/vault.yml.example group_vars/all/vault.yml
# edit the placeholder values
ansible-vault encrypt group_vars/all/vault.yml
head -1 group_vars/all/vault.yml   # Expect: $ANSIBLE_VAULT;1.1;AES256
```

Keys used by this stage (from [`group_vars/all/vault.yml.example`](../group_vars/all/vault.yml.example)). `inventory.yml` maps them to `dnac_username` / `dnac_password`, so no `dnac_*` keys are set in the vault:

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
      "HierarchyParent": "Global/PODS",
      "HierarchyArea":   "POD 0",
      "HierarchyBldg":   "Building P0",
      "HierarchyFloor":  "Floor 1",
      "device_list":     "<ip1,ip2,...> or null",
      ...
    }
  ]
}
```

This playbook only processes entries where `device_list` is non-null. From those entries it reads `device_list` and the four `Hierarchy*` fields; all other fields are ignored.

> **Note on the old `devices.json` format:** Previous versions of this playbook read a separate `devices.json` file containing `DeviceList` (PascalCase) and a flat `HierarchyName` string. `settings.json` consolidates all project data into one file and uses `device_list` (snake_case) and split hierarchy fields instead.

### The `device_list` Field

`device_list` is a **comma-separated string** of management IP addresses (not a JSON array). The playbook splits and trims the string into an `ip_address_list` for the discovery module.

```json
"device_list": "198.19.1.1,198.19.1.2,198.19.1.3,198.19.1.4,198.19.1.5,198.19.1.6"
```

**After splitting:**

```yaml
ip_address_list:
  - 198.19.1.1
  - 198.19.1.2
  - 198.19.1.3
  - 198.19.1.4
  - 198.19.1.5
  - 198.19.1.6
```

> Entries where `device_list` is `null` or empty (e.g., area or building nodes that have no directly managed devices) are automatically skipped.

### Site Path Reconstruction

Because `settings.json` splits the hierarchy into separate fields instead of a flat `HierarchyName` string, the playbook reconstructs the site path using a Jinja2 conditional — the **deepest non-null level** determines the path:

```jinja2
{%- if floor -%}
  {%- set disc_name = parent + '/' + area + '/' + bldg + '/' + floor -%}
{%- elif bldg -%}
  {%- set disc_name = parent + '/' + area + '/' + bldg -%}
{%- elif area -%}
  {%- set disc_name = parent + '/' + area -%}
{%- else -%}
  {%- set disc_name = parent -%}
{%- endif -%}
```

**Example reconstruction:**

```
HierarchyParent: "Global/PODS"
HierarchyArea:   "POD 0"
HierarchyBldg:   "Building P0"
HierarchyFloor:  "Floor 1"
→ disc_name = "Global/PODS/POD 0/Building P0/Floor 1"
```

This reconstructed path (`disc_name`) is used as the `discovery_name` passed to the module, so it appears in the CatC **Discovery** view and in the discovery job history.

### Full Example

```json
{
  "project": [
    {
      "HierarchyParent": "Global/PODS",
      "HierarchyArea":   "POD 0",
      "HierarchyBldg":   "Building P0",
      "HierarchyFloor":  "Floor 1",
      "HierarchyBldgAddress": "300 E Tasman Dr, San Jose, CA",
      "device_list": "198.19.1.1,198.19.1.2,198.19.1.3,198.19.1.4,198.19.1.5,198.19.1.6",
      "device_credentials": {
        "cli_credential":     { "description": "CLI-net-admin", "username": "net-admin" },
        "snmp_v2c_read":      { "description": "RO" },
        "snmp_v2c_write":     { "description": "RW" },
        "netconf_credential": { "description": "NETCONF-netadmin", "netconf_port": "830" }
      },
      "network_profile": {
        "profile_name": "BGP-EVPN-Switching",
        "DayNTemplateNames": [
          {
            "TemplateName":   "BGP-EVPN-BUILD.j2",
            "TemplateTag":    "DEMO",
            "Project":        "Building P0",
            "TemplateTarget": ["198.19.1.1","198.19.1.2","198.19.1.3","198.19.1.4","198.19.1.5","198.19.1.6"],
            "DeployTemplate": true
          }
        ]
      }
    }
  ]
}
```

This entry has a `device_list` — one discovery job will be submitted covering all six IPs under the reconstructed site path `Global/PODS/POD 0/Building P0/Floor 1`.

---

## Playbook Walkthrough — Step by Step

### Step 1: Load and Validate Input Data

The shared `catc_common` role runs before the `device_discovery` role ([`roles/catc_common/tasks/load_settings.yml`](../roles/catc_common/tasks/load_settings.yml)). It first asserts that `settings_json_path` is set, then resolves the path to absolute (relative paths are expanded from the inventory folder, `Support/Resources/Ansible`), then `lookup('file', catc_common_settings_path) | from_json` reads and parses the JSON in one step. A second `assert` task validates the shape before any processing begins.

```yaml
- name: Require settings_json_path
  ansible.builtin.assert:
    that:
      - settings_json_path is defined
      - settings_json_path is string
      - settings_json_path | length > 0
    fail_msg: "Set settings_json_path in inventory.yml or with -e settings_json_path=..."
    quiet: true

# set_fact creates a variable (a fact) that later tasks and roles can read.
- name: Resolve settings_json_path to absolute
  ansible.builtin.set_fact:
    catc_common_settings_path: >-
      {{ settings_json_path if settings_json_path.startswith('/')
         else (inventory_dir + '/' + settings_json_path) | ansible.builtin.normpath }}

# settings_data keeps its pre-refactor name: every stage role reads it.
# lookup('file') reads the file on this machine; from_json turns the text into data.
- name: Load settings JSON
  ansible.builtin.set_fact:  # noqa: var-naming[no-role-prefix]
    settings_data: "{{ lookup('ansible.builtin.file', catc_common_settings_path) | from_json }}"

- name: Validate that project key exists in settings data
  # Fail fast with a helpful message if the JSON has the wrong shape,
  # rather than producing cryptic errors deeper in the stage.
  ansible.builtin.assert:
    that: settings_data.project is defined and settings_data.project | length > 0
    fail_msg: "settings.json must contain a non-empty 'project' list."
    success_msg: "Settings data loaded — {{ settings_data.project | length }} entries found."
```

Steps 2–4 run in [`roles/device_discovery/tasks/main.yml`](../roles/device_discovery/tasks/main.yml).

### Step 2: Build Discovery Config List

**Purpose:** Iterate over `settings_data.project`, extract entries with a non-null `device_list`, split the IP string, reconstruct the site path from split hierarchy fields, and build the complete discovery module config dict for each. The `Validate discovery list is non-empty` assert then stops the play if no entry has a `device_list`.

```yaml
- name: Build discovery config list
  ansible.builtin.set_fact:
    discovery_list: >-
      {%- set ns = namespace(result=[]) -%}
      {%- for entry in settings_data.project -%}
        {%- if entry.device_list -%}
          {%- set ips = entry.device_list.split(',') | map('trim') | list -%}
          {%- set parent = entry.HierarchyParent | default('Global') -%}
          {%- set area   = entry.HierarchyArea   | default('') -%}
          {%- set bldg   = entry.HierarchyBldg   | default('') -%}
          {%- set floor  = entry.HierarchyFloor  | default('') -%}
          {%- if floor -%}
            {%- set disc_name = parent + '/' + area + '/' + bldg + '/' + floor -%}
          {%- elif bldg -%}
            {%- set disc_name = parent + '/' + area + '/' + bldg -%}
          {%- elif area -%}
            {%- set disc_name = parent + '/' + area -%}
          {%- else -%}
            {%- set disc_name = parent -%}
          {%- endif -%}
          {%- set disc = {
            'discovery_name': disc_name,
            'discovery_type': 'MULTI RANGE',
            'ip_address_list': ips,
            'protocol_order': 'ssh',
            'retry': 5,
            'timeout': 3,
            'preferred_mgmt_ip_method': 'UseLoopBack',
            'discovery_specific_credentials': {
              'net_conf_port': '830'
            },
            'global_credentials': {
              'cli_credentials_list': [{'description': 'CLI-net-admin', 'username': 'net-admin'}],
              'snmp_v2_read_credential_list': [{'description': 'RO'}],
              'snmp_v2_write_credential_list': [{'description': 'RW'}],
              'net_conf_port_list': [{'description': 'NETCONF-netadmin'}]
            }
          } -%}
          {%- set ns.result = ns.result + [disc] -%}
        {%- endif -%}
      {%- endfor -%}
      {{ ns.result }}

# assert stops the play if no settings.json entry has a device_list.
- name: Validate discovery list is non-empty
  ansible.builtin.assert:
    that: discovery_list | length > 0
    fail_msg: "No entries with device_list found in input JSON."
    success_msg: "{{ discovery_list | length }} discovery task(s) to run."
```

**Transformation trace:**

```
Input entry:
  HierarchyParent: "Global/PODS"
  HierarchyArea:   "POD 0"
  HierarchyBldg:   "Building P0"
  HierarchyFloor:  "Floor 1"
  device_list:     "198.19.1.1,198.19.1.2,198.19.1.3"

Processing:
  1. entry.device_list is truthy → enter block
  2. ips = ["198.19.1.1", "198.19.1.2", "198.19.1.3"]
  3. disc_name = "Global/PODS/POD 0/Building P0/Floor 1"
  4. Build disc dict with disc_name as discovery_name

Output discovery_list[0]:
  {
    "discovery_name":           "Global/PODS/POD 0/Building P0/Floor 1",
    "discovery_type":           "MULTI RANGE",
    "ip_address_list":          ["198.19.1.1", "198.19.1.2", "198.19.1.3"],
    "protocol_order":           "ssh",
    "retry":                    5,
    "timeout":                  3,
    "preferred_mgmt_ip_method": "UseLoopBack",
    "discovery_specific_credentials": { "net_conf_port": "830" },
    "global_credentials": {
      "cli_credentials_list":          [{"description": "CLI-net-admin", "username": "net-admin"}],
      "snmp_v2_read_credential_list":  [{"description": "RO"}],
      "snmp_v2_write_credential_list": [{"description": "RW"}],
      "net_conf_port_list":            [{"description": "NETCONF-netadmin"}]
    }
  }
```

### Step 3: Run Device Discovery

**Purpose:** Loop over `discovery_list` and submit each job to CatC.

```yaml
# loop runs the module once per discovery entry; item is the current entry.
# Connection settings come from module_defaults in the playbook, hence the noqa.
- name: "Discover devices"  # noqa: args[module]
  cisco.dnac.discovery_workflow_manager:
    state: merged
    config:
      - "{{ item }}"
  loop: "{{ discovery_list }}"
```

Each iteration submits one discovery job. CatC processes the job asynchronously — the module monitors the job status and waits for completion before returning. If a discovery with the same name already exists (for example from an earlier run), the module deletes it first and then starts the new one. Devices that do not respond do not fail the task; they are listed as unreachable in the CatC Discovery view.

#### Credential references, not secrets

The `global_credentials` block contains **description + username** pairs only, not passwords. The module looks up these descriptions in the global credentials that stage 03 created in CatC and passes the matching credential IDs to the discovery job, so the secrets stay in CatC. This prevents credentials being embedded in `settings.json`.

```json
"cli_credentials_list": [
  {
    "description": "CLI-net-admin",     ← matches description set in stage 03
    "username":    "net-admin"          ← required: CLI credentials match on description and username
  }
]
```

> **NETCONF credential name:** The global credential created by stage 03 has description `NETCONF-netadmin`. The discovery config references it by this exact description. The earlier `NETCONF-net-admin` (with extra hyphen) was the old name and no longer applies.

### Step 4: Summary

```yaml
- name: Device discovery complete
  ansible.builtin.debug:
    msg:
      - "Device discovery submitted successfully"
      - "Discovery tasks run: {{ discovery_list | length }}"
      - "Devices targeted: {{ discovery_list | map(attribute='ip_address_list') | flatten | join(', ') }}"
```

---

## Discovery Module Parameters Reference

| Parameter | Value | Description |
|-----------|-------|-------------|
| `discovery_type` | `MULTI RANGE` | Treats each IP in the list as an individual target (not a subnet). Use `RANGE` for contiguous subnets or `CDP`/`LLDP` for topology-based discovery. |
| `protocol_order` | `ssh` | Primary protocol for device communication. Can also be `telnet` or `ssh,telnet`. |
| `retry` | `5` | Number of connection retry attempts per device. |
| `timeout` | `3` | Seconds to wait for each connection attempt. |
| `discovery_specific_credentials.net_conf_port` | `830` | NETCONF port passed to the discovery job. Must be placed under `discovery_specific_credentials` — the module reads it from there only. A top-level `netconf_port` field is silently ignored. |
| `preferred_mgmt_ip_method` | `UseLoopBack` | Prefer loopback interfaces as the management IP. Use `None` to use the discovery IP as-is. |

---

## Data Transformation Reference

```
settings.json
└── project[]
    └── [n].device_list  (non-null entries only)
        "198.19.1.1,198.19.1.2, 198.19.1.3"
              │
              ▼ Step 2 — split(',') | map('trim') | list + reconstruct site path
        ip_address_list = ["198.19.1.1", "198.19.1.2", "198.19.1.3"]
        disc_name       = "Global/PODS/POD 0/Building P0/Floor 1"
              │
              ▼ Build disc dict
        discovery_list[n] = {
          discovery_name: "Global/PODS/POD 0/Building P0/Floor 1",
          discovery_type: "MULTI RANGE",
          ip_address_list: [...],
          global_credentials: {
            cli_credentials_list: [{"description": "CLI-net-admin", ...}],
            net_conf_port_list:   [{"description": "NETCONF-netadmin"}],
            ...
          }
        }
              │
              ▼ Step 3 — loop + module call
        cisco.dnac.discovery_workflow_manager (state: merged)
        → POST /dna/intent/api/v1/discovery
        → GET  /dna/intent/api/v1/task/{taskId}  (wait for the create task)
        → GET  /dna/intent/api/v1/discovery/{startIndex}/{recordsToReturn}  (poll by name until Complete)
        → GET  /dna/intent/api/v1/discovery/{id}/network-device  (per-device reachability)
```

**Before — `settings.json` entry:**

```json
{
  "HierarchyParent": "Global/PODS",
  "HierarchyArea":   "POD 0",
  "HierarchyBldg":   "Building P0",
  "HierarchyFloor":  "Floor 1",
  "device_list":     "198.19.1.1,198.19.1.2,198.19.1.3,198.19.1.4,198.19.1.5, 198.19.1.6"
}
```

> `device_list` is a raw comma-separated string with optional whitespace around entries. The Jinja2 expression `entry.device_list.split(',') | map('trim') | list` strips whitespace from each token before building the list. Only entries where `device_list` is non-null produce a discovery item.

**After — `discovery_list[0]`** (submitted to `discovery_workflow_manager`):

```json
{
  "discovery_name":              "Global/PODS/POD 0/Building P0/Floor 1",
  "discovery_type":              "MULTI RANGE",
  "ip_address_list":             ["198.19.1.1", "198.19.1.2", "198.19.1.3", "198.19.1.4", "198.19.1.5", "198.19.1.6"],
  "protocol_order":              "ssh",
  "retry":                       5,
  "timeout":                     3,
  "preferred_mgmt_ip_method":    "UseLoopBack",
  "discovery_specific_credentials": { "net_conf_port": "830" },
  "global_credentials": {
    "cli_credentials_list":          [{ "description": "CLI-net-admin", "username": "net-admin" }],
    "snmp_v2_read_credential_list":  [{ "description": "RO" }],
    "snmp_v2_write_credential_list": [{ "description": "RW" }],
    "net_conf_port_list":            [{ "description": "NETCONF-netadmin" }]
  }
}
```

Each `discovery_list` item triggers one `POST /dna/intent/api/v1/discovery` call (after the module deletes any earlier discovery with the same name). The module then polls the discovery list by name until the job is `Complete` and reads the per-device reachability from `GET /dna/intent/api/v1/discovery/{id}/network-device`.

---

## Running the Playbook

Run every command from the Ansible root. `ansible.cfg` supplies the inventory and the vault password file.

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
```

### Discover devices using the default input file

```bash
ansible-playbook playbooks/04_device_discovery.yml
```

### Override the input file at runtime

```bash
ansible-playbook playbooks/04_device_discovery.yml \
  -e settings_json_path=/absolute/path/to/settings.json
```

### Use a different project's settings

The relative path is resolved from `Support/Resources/Ansible`.

```bash
ansible-playbook playbooks/04_device_discovery.yml \
  -e settings_json_path=../../../Projects/TRADITIONAL/Settings/settings.json
```

---

## Debug Mode

Stage 04 has no debug tasks. To trace the `cisco.dnac` SDK calls, add `-e catc_debug=true`:

```bash
ansible-playbook playbooks/04_device_discovery.yml -e catc_debug=true
```

---

## Expected Output

```
TASK [catc_common : Validate that project key exists in settings data] *********
ok: [catalyst_center] => { "msg": "Settings data loaded — 1 entries found." }

TASK [device_discovery : Validate discovery list is non-empty] *****************
ok: [catalyst_center] => { "msg": "1 discovery task(s) to run." }

TASK [device_discovery : Discover devices] *************************************
changed: [catalyst_center] => (item={'discovery_name': 'Global/PODS/POD 0/Building P0/Floor 1', 'discovery_type': 'MULTI RANGE', ...})

TASK [device_discovery : Device discovery complete] ****************************
ok: [catalyst_center] => {
    "msg": [
        "Device discovery submitted successfully",
        "Discovery tasks run: 1",
        "Devices targeted: 198.19.1.1, 198.19.1.2, 198.19.1.3, 198.19.1.4, 198.19.1.5, 198.19.1.6"
    ]
}

PLAY RECAP *********************************************************************
catalyst_center : ok=8   changed=1   unreachable=0   failed=0   skipped=0
```

After discovery completes, devices appear in **CatC → Provision → Inventory** with status `Reachable`. They are not yet assigned to a site — proceed with [05 — Assign To Site](05-assign-to-site.md).

---

## Troubleshooting

| Symptom | Likely Cause | Resolution |
|---------|-------------|------------|
| `No entries with device_list found` | All entries have `null` device_list | Add IP addresses to the `device_list` field in `settings.json` |
| `Please provide atleast one valid CLI credential to perform Discovery` (or the SNMP version of this message) | CLI/SNMP credential description not in CatC | Run stage 03 (`playbooks/03_credentials.yml`) first to create global credentials |
| Discovery job stuck / times out | Devices unreachable from CatC | Verify IP reachability from the CatC appliance to the device IPs |
| Devices show `Unreachable` | Wrong credentials or SSH not enabled | Verify CLI credentials in stage 03 (`settings.json` `device_credentials`) match the device configuration |
| `NETCONF connection refused` | NETCONF not enabled on device | Configure `netconf-yang` on the device, or remove the NETCONF credential from the discovery config |
| Discovery runs without the NETCONF credential (no error) | Credential name mismatch: the module skips a NETCONF description it cannot find in CatC | Credential created in stage 03 must have description `NETCONF-netadmin` (no hyphen before `netadmin`) |
| Only one discovery job is listed for two project entries | Both entries resolve to the same site path; the module deletes an existing discovery with the same name before it starts the new one | Each project entry must produce a unique site path from its hierarchy fields |
| `dnac_version mismatch` | SDK version exceeds appliance version | Set `catc_version: "2.3.7.9"` in `inventory.yml` (`dnac_version` is derived from it) |
| TLS errors | Self-signed certificate | Set `catc_verify: false` in `inventory.yml` for lab environments (`dnac_verify` is derived from it) |
