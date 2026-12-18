# 05 — Cisco Catalyst Center: Assign Devices to Site Automation

> **Playbook:** [`playbooks/05_assign_to_site.yml`](../playbooks/05_assign_to_site.yml)  
> **Role:** [`roles/site_assignment/`](../roles/site_assignment/) — `tasks/main.yml`  
> **Shared role:** [`roles/catc_common/`](../roles/catc_common/) — loads and validates `settings.json`  
> **Modules:** `cisco.dnac.site_info`, `cisco.dnac.assign_device_to_site`  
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
   - [Step 2: Build Per-Site Assignment Map](#step-2-build-per-site-assignment-map)
   - [Step 3: Look Up Site UUIDs](#step-3-look-up-site-uuids)
   - [Step 4: Assign Devices to Their Site](#step-4-assign-devices-to-their-site)
   - [Step 5: Summary](#step-5-summary)
8. [Data Transformation Reference](#data-transformation-reference)
9. [Running the Playbook](#running-the-playbook)
10. [Debug Mode](#debug-mode)
11. [Expected Output](#expected-output)
12. [Troubleshooting](#troubleshooting)

---

## Overview

This playbook assigns already-discovered devices to their designated sites in Cisco Catalyst Center. After [04 — Device Discovery](04-device-discovery.md) adds devices to the CatC inventory, they appear in the **Global** site by default. This playbook reads the same `settings.json` file, reconstructs each site path from split hierarchy fields, groups device IPs by target site, looks up the site UUID from CatC, and calls `assign_device_to_site` to move each device into its correct site position.

Site assignment is a prerequisite for template deployment, SWIM software management, and network profile application — all of which require devices to be anchored to a specific site.

### What it does

| Action | Module |
|--------|--------|
| Loads and validates input JSON | `lookup('file', path) \| from_json` + Jinja2 filters |
| Reconstructs site path from split hierarchy fields | Jinja2 conditional — deepest non-null level wins |
| Groups IPs by target site path | `set_fact` with dict accumulation |
| Resolves site name → UUID | `cisco.dnac.site_info` |
| Assigns IP list to site UUID | `cisco.dnac.assign_device_to_site` |

## API Endpoints and Modules Summary

### Modules Summary

| Collection | Module | Purpose in this playbook | Module Docs |
|---|---|---|---|
| cisco.dnac | site_info | Resolve target site UUID for each reconstructed hierarchy path | cisco.dnac 6.46.0: [site_info](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/site_info/) |
| cisco.dnac | assign_device_to_site | Assign one or more discovered devices to the resolved site | cisco.dnac 6.46.0: [assign_device_to_site](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/assign_device_to_site/) |

### Endpoint Summary by Phase

| Phase | HTTP | Endpoint | Why it is used | API Docs |
|---|---|---|---|---|
| Site lookup | module-managed | Site lookup endpoints used by site_info | Translate hierarchy path into site UUID | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Device assignment | module-managed | Device-to-site assignment endpoints used by assign_device_to_site | Move discovered devices from Global to target site | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |

### Notes

- This workflow is module-driven; no direct uri tasks are used.
- Assignment requires both existing site hierarchy (stage 01) and discovered devices (stage 04).


### Logical Flow

The diagram below shows every decision point and state transition from startup to completion:

![Logical Flow](diagrams/05-assign-to-site-logical-flow.png)

> Source: [`diagrams/05-assign-to-site-logical-flow.drawio`](diagrams/05-assign-to-site-logical-flow.drawio). Edit it in draw.io, then re-export the PNG from `docs/`: `drawio --export --format png --scale 2 --border 0 --output diagrams/05-assign-to-site-logical-flow.png diagrams/05-assign-to-site-logical-flow.drawio`

### Playbook ordering dependency

```
01 Site Hierarchy  →  02 Settings  →  03 Credentials  →  04 Discovery
                                                                  ↓
                                                      05 Assign to Site (this)
                                                                  ↓
                                         06 Templates  →  07 Network Profile
                                                                  ↓
                                                     08 Provision Devices
                                                                  ↓
                                                   09 Composite Deployment
```

Devices must exist in the CatC inventory (discovered by stage 04) before they can be assigned. Sites must exist (created by stage 01) before they can receive devices. [`playbooks/00_site_deploy.yml`](../playbooks/00_site_deploy.yml) runs stages 01–09 in order.

---

## Prerequisites

| Requirement | Version / Notes |
|-------------|----------------|
| Ansible | >= 2.15 |
| Python | >= 3.9 |
| `dnacentersdk` | >= 2.11.0 |
| `cisco.dnac` collection | 6.46.0 |
| Cisco Catalyst Center | >= 2.3.7.6 |
| Site hierarchy | Must exist (run stage 01 first) |
| Devices in inventory | Must be discovered (run stage 04 first) |

---

## Directory Structure

Stage 05 files inside the shared Ansible project:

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
│   └── 05_assign_to_site.yml   # Playbook: module_defaults + roles
├── roles/
│   ├── catc_common/            # Shared: resolve, load and validate settings.json (Step 1)
│   │   └── tasks/
│   │       ├── main.yml
│   │       └── load_settings.yml
│   └── site_assignment/
│       └── tasks/
│           └── main.yml        # Steps 2–5
└── docs/
    ├── 05-assign-to-site.md    # This file
    └── diagrams/
        ├── 05-assign-to-site-logical-flow.drawio  # draw.io source — edit in draw.io, then re-export the PNG
        └── 05-assign-to-site-logical-flow.png  # Rendered flowchart (referenced by this doc)
```

Links: [ansible.cfg](../ansible.cfg) · [inventory.yml](../inventory.yml) · [vault.yml.example](../group_vars/all/vault.yml.example) · [requirements.txt](../requirements.txt) · [requirements.yml](../requirements.yml) · [05_assign_to_site.yml](../playbooks/05_assign_to_site.yml) · [catc_common/tasks/load_settings.yml](../roles/catc_common/tasks/load_settings.yml) · [site_assignment/tasks/main.yml](../roles/site_assignment/tasks/main.yml)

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
| `dnac_*` | Values passed to `cisco.dnac.site_info` / `assign_device_to_site` via `module_defaults`; derived from `catc_*` |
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

This playbook only processes entries where `device_list` is non-null. The reconstructed site path from that entry becomes the target site for all IPs in its `device_list`.

> **Note on the old `devices.json` format:** Previous versions of this playbook read `DeviceList` (PascalCase) and a flat `HierarchyName` string from a separate `devices.json` file. `settings.json` consolidates all project data and uses `device_list` (snake_case) and split hierarchy fields instead.

### The `device_list` Field

`device_list` is a **comma-separated string** of management IP addresses matching the addresses used during discovery. These must be the management IPs as CatC resolved them — if `preferred_mgmt_ip_method: UseLoopBack` was used in stage 04, these must be the loopback addresses.

```json
"device_list": "198.19.1.1,198.19.1.2,198.19.1.3,198.19.1.4,198.19.1.5,198.19.1.6"
```

### Site Path Reconstruction

Because `settings.json` uses split hierarchy fields instead of a flat `HierarchyName` string, the playbook reconstructs the target site path using a Jinja2 conditional — the **deepest non-null level** determines the path:

```jinja2
{%- set parent = entry.HierarchyParent | default('Global') -%}
{%- set area = entry.HierarchyArea | default('') -%}
{%- set bldg = entry.HierarchyBldg | default('') -%}
{%- set floor = entry.HierarchyFloor | default('') -%}
{%- if floor -%}
  {%- set site = parent + '/' + area + '/' + bldg + '/' + floor -%}
{%- elif bldg -%}
  {%- set site = parent + '/' + area + '/' + bldg -%}
{%- elif area -%}
  {%- set site = parent + '/' + area -%}
{%- else -%}
  {%- set site = parent -%}
{%- endif -%}
```

**Example reconstruction:**

```
HierarchyParent: "Global/PODS"
HierarchyArea:   "POD 0"
HierarchyBldg:   "Building P0"
HierarchyFloor:  "Floor 1"
→ site = "Global/PODS/POD 0/Building P0/Floor 1"
```

### Full Example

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

This entry will assign all six devices to `Global/PODS/POD 0/Building P0/Floor 1`.

---

## Playbook Walkthrough — Step by Step

### Step 1: Load and Validate Input Data

The shared `catc_common` role runs before the `site_assignment` role ([`roles/catc_common/tasks/load_settings.yml`](../roles/catc_common/tasks/load_settings.yml)). It first asserts that `settings_json_path` is set, resolves the path to absolute (relative paths are expanded from the inventory folder, `Support/Resources/Ansible`), then `lookup('file', catc_common_settings_path) | from_json` reads and parses the JSON in one step. A second `assert` task validates the shape before any processing begins.

```yaml
# assert fails the play with fail_msg if any condition is false; quiet: true hides the
# per-condition output when it passes.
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

Steps 2–5 run in [`roles/site_assignment/tasks/main.yml`](../roles/site_assignment/tasks/main.yml).

### Step 2: Build Per-Site Assignment Map

**Purpose:** Create a dictionary that maps each unique reconstructed site path to the accumulated list of IPs that belong to it. Using a dict (keyed by site path) naturally merges IPs when multiple entries share the same target site.

```yaml
- name: Build per-site assignment map
  ansible.builtin.set_fact:
    site_device_map: >-
      {%- set ns = namespace(result={}) -%}
      {%- for entry in settings_data.project -%}
        {%- if entry.device_list -%}
          {%- set ips = entry.device_list.split(',') | map('trim') | list -%}
          {%- set parent = entry.HierarchyParent | default('Global') -%}
          {%- set area = entry.HierarchyArea | default('') -%}
          {%- set bldg = entry.HierarchyBldg | default('') -%}
          {%- set floor = entry.HierarchyFloor | default('') -%}
          {%- if floor -%}
            {%- set site = parent + '/' + area + '/' + bldg + '/' + floor -%}
          {%- elif bldg -%}
            {%- set site = parent + '/' + area + '/' + bldg -%}
          {%- elif area -%}
            {%- set site = parent + '/' + area -%}
          {%- else -%}
            {%- set site = parent -%}
          {%- endif -%}
          {%- if site in ns.result -%}
            {%- set ns.result = ns.result | combine({site: ns.result[site] + ips}) -%}
          {%- else -%}
            {%- set ns.result = ns.result | combine({site: ips}) -%}
          {%- endif -%}
        {%- endif -%}
      {%- endfor -%}
      {{ ns.result }}

# assert stops the play if no settings.json entry has a device_list.
- name: Validate assignment map is non-empty
  ansible.builtin.assert:
    that: site_device_map | length > 0
    fail_msg: "No entries with device_list found in input JSON."
    success_msg: "{{ site_device_map | length }} site(s) to assign devices to."
```

The `Validate assignment map is non-empty` assert then stops the play with `No entries with device_list found in input JSON.` if no entry has a `device_list`.

**Transformation trace:**

```
Input (1 entry with device_list):
  HierarchyParent/Area/Bldg/Floor → "Global/PODS/POD 0/Building P0/Floor 1"
  device_list: "198.19.1.1,198.19.1.2,198.19.1.3,198.19.1.4,198.19.1.5,198.19.1.6"

Output site_device_map:
  {
    "Global/PODS/POD 0/Building P0/Floor 1": [
      "198.19.1.1", "198.19.1.2", "198.19.1.3",
      "198.19.1.4", "198.19.1.5", "198.19.1.6"
    ]
  }
```

### Step 3: Look Up Site UUIDs

**Purpose:** For each unique site path in `site_device_map`, query CatC's site API to retrieve the internal UUID. The `assign_device_to_site` API requires the UUID, not the human-readable path.

```yaml
- name: "Look up site UUIDs"
  cisco.dnac.site_info:
    name: "{{ item.key }}"
  loop: "{{ site_device_map | dict2items }}"
  register: site_info_results
```

`dict2items` converts the map into a list of `{key: "<site path>", value: [...ips...]}` objects, making it iterable. The `site_info` module is **read-only** — it simply returns the site details for the given name.

**Example `site_info_results.results[0].dnac_response`:**

```json
{
  "response": [
    {
      "id":                  "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
      "name":                "Floor 1",
      "siteNameHierarchy":   "Global/PODS/POD 0/Building P0/Floor 1"
    }
  ]
}
```

The UUID (`id`) is extracted in Step 4 using: `item.dnac_response.response[0].id`

### Step 4: Assign Devices to Their Site

**Purpose:** Loop over the `site_info_results` (one result per site), build the device list from `site_device_map`, and call `assign_device_to_site`.

```yaml
- name: Assign devices to site
  cisco.dnac.assign_device_to_site:
    siteId: "{{ item.dnac_response.response[0].id }}"
    device: >-
      {%- set ns = namespace(result=[]) -%}
      {%- for ip in site_device_map[item.item.key] -%}
        {%- set ns.result = ns.result + [{'ip': ip}] -%}
      {%- endfor -%}
      {{ ns.result }}
  loop: "{{ site_info_results.results }}"
  loop_control:
    label: "{{ item.item.key }}"
```

#### Understanding the loop variable structure

| Expression | Resolves to |
|-----------|-------------|
| `item` | One result from `site_info_results.results` |
| `item.item` | The original loop item passed to `site_info` (a `{key, value}` dict from `dict2items`) |
| `item.item.key` | The site path (e.g. `"Global/PODS/POD 0/Building P0/Floor 1"`) |
| `item.dnac_response.response[0].id` | The site UUID returned by `site_info` |
| `site_device_map[item.item.key]` | The IP list for this site |

#### The `device` parameter format

The `assign_device_to_site` module expects the `device` parameter as a **list of `{ip: "<address>"}` objects**, not a flat list of strings:

```yaml
# Correct format
device:
  - ip: "198.19.1.1"
  - ip: "198.19.1.2"
  - ip: "198.19.1.3"

# Incorrect — will fail
device:
  - "198.19.1.1"
  - "198.19.1.2"
```

**Complete transformation example:**

```
site_device_map["Global/.../Floor 1"] = ["198.19.1.1", "198.19.1.2"]

site_info result for "Global/.../Floor 1":
  → id = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"

assign_device_to_site call:
  siteId: "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
  device:
    - ip: "198.19.1.1"
    - ip: "198.19.1.2"

API endpoint: POST /dna/intent/api/v1/assign-device-to-site/{siteId}/device
```

### Step 5: Summary

```yaml
- name: Site assignment complete
  ansible.builtin.debug:
    msg:
      - "Device-to-site assignment submitted successfully"
      - "Sites processed: {{ site_device_map.keys() | list | join(', ') }}"
      - "Total devices assigned: {{ site_device_map.values() | map('length') | sum }}"
```

`site_device_map.values() | map('length') | sum` extracts the length of each IP list and sums them — giving the total count of devices assigned across all sites.

---

## Data Transformation Reference

```
settings.json
└── project[]
    └── [n].HierarchyParent/Area/Bldg/Floor + device_list  (non-null device_list only)
              │
              ▼ Step 2 — reconstruct site path + dict accumulation
    site_device_map = {
      "Global/PODS/POD 0/Building P0/Floor 1": [
        "198.19.1.1", "198.19.1.2", "198.19.1.3",
        "198.19.1.4", "198.19.1.5", "198.19.1.6"
      ]
    }
              │
              ▼ Step 3 — site_info lookup (dict2items loop)
    site_info_results.results[0].dnac_response.response[0].id
      = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
              │
              ▼ Step 4 — IP list → [{ip: ...}] objects + assign
    cisco.dnac.assign_device_to_site:
      siteId: "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
      device: [{ip: "198.19.1.1"}, {ip: "198.19.1.2"}, ...]

    → POST /dna/intent/api/v1/assign-device-to-site/{siteId}/device
```

**Before — `settings.json` `project[]` (excerpt):**

```json
[
  {
    "HierarchyParent": "Global/PODS",
    "HierarchyArea":   "POD 0",
    "HierarchyBldg":   "Building P0",
    "HierarchyFloor":  "Floor 1",
    "device_list": "198.19.1.1,198.19.1.2,198.19.1.3,198.19.1.4,198.19.1.5,198.19.1.6"
  }
]
```

> Entries without a `device_list` (null or empty) are skipped. IPs in the other entries are split, trimmed, and accumulated into a dict keyed by the reconstructed site path. If two entries reconstruct the same site path, their IP lists are merged automatically via the namespace accumulator.

**After — `site_device_map` (Step 2):**

```json
{
  "Global/PODS/POD 0/Building P0/Floor 1": [
    "198.19.1.1", "198.19.1.2", "198.19.1.3",
    "198.19.1.4", "198.19.1.5", "198.19.1.6"
  ]
}
```

**After — per-site assign payload (Step 4):**

```json
{
  "siteId": "5b689937-4e5f-6a7b-8c9d-0e1f2a3b4c5d",
  "device": [
    { "ip": "198.19.1.1" }, { "ip": "198.19.1.2" }, { "ip": "198.19.1.3" },
    { "ip": "198.19.1.4" }, { "ip": "198.19.1.5" }, { "ip": "198.19.1.6" }
  ]
}
```

The `siteId` is resolved from `site_info_results.results[n].dnac_response.response[0].id` — a `cisco.dnac.site_info` lookup keyed by the site path string from `site_device_map`. The IP list is converted from a plain string list to `[{ip: ...}]` objects inline in the module parameters.

---

## Running the Playbook

Run every command from the Ansible root. `ansible.cfg` supplies the inventory and the vault password file.

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
```

### Assign devices using the default input file

```bash
ansible-playbook playbooks/05_assign_to_site.yml
```

### Override the input file at runtime

```bash
ansible-playbook playbooks/05_assign_to_site.yml \
  -e settings_json_path=/absolute/path/to/settings.json
```

### Use a different project's settings

The relative path is resolved from `Support/Resources/Ansible`.

```bash
ansible-playbook playbooks/05_assign_to_site.yml \
  -e settings_json_path=../../../Projects/TRADITIONAL/Settings/settings.json
```

---

## Debug Mode

Stage 05 has no debug tasks. To trace the `cisco.dnac` SDK calls, add `-e catc_debug=true`:

```bash
ansible-playbook playbooks/05_assign_to_site.yml -e catc_debug=true
```

---

## Expected Output

```
TASK [catc_common : Validate that project key exists in settings data] *********
ok: [catalyst_center] => { "msg": "Settings data loaded — 1 entries found." }

TASK [site_assignment : Validate assignment map is non-empty] ******************
ok: [catalyst_center] => { "msg": "1 site(s) to assign devices to." }

TASK [site_assignment : Look up site UUIDs] ************************************
ok: [catalyst_center] => (item={'key': 'Global/PODS/POD 0/Building P0/Floor 1', 'value': ['198.19.1.1', '198.19.1.2', '198.19.1.3', '198.19.1.4', '198.19.1.5', '198.19.1.6']})

TASK [site_assignment : Assign devices to site] ********************************
changed: [catalyst_center] => (item=Global/PODS/POD 0/Building P0/Floor 1)

TASK [site_assignment : Site assignment complete] ******************************
ok: [catalyst_center] => {
    "msg": [
        "Device-to-site assignment submitted successfully",
        "Sites processed: Global/PODS/POD 0/Building P0/Floor 1",
        "Total devices assigned: 6"
    ]
}

PLAY RECAP *********************************************************************
catalyst_center : ok=9   changed=1   unreachable=0   failed=0   skipped=0
```

After assignment, devices appear under the correct site in **CatC → Provision → Inventory**. They are now eligible for template deployment and network profile application.

---

## Troubleshooting

| Symptom | Likely Cause | Resolution |
|---------|-------------|------------|
| `No entries with device_list found` | All `device_list` values are null | Add IP addresses to the `device_list` field for floor-level entries in `settings.json` |
| `Site not found` | Reconstructed site path does not exist in CatC | Run stage 01 (`playbooks/01_site_hierarchy.yml`) first to create the site hierarchy. Verify `HierarchyParent/Area/Bldg/Floor` values match exactly. |
| `Device not found` | Device IP not in the CatC inventory | Run stage 04 (`playbooks/04_device_discovery.yml`) first to discover the devices |
| `Device already assigned` | Device already in the correct site | Idempotent — the module will not error, it confirms the existing assignment |
| `list object has no element 0` (from `response[0].id`) | `site_info` returned an empty `response` | Verify the reconstructed site path matches exactly what was created in stage 01 (case-sensitive, spaces included) |
| `IP must match management IP` | CatC resolved to loopback but input has interface IP | Use the loopback IP (same address used as `preferred_mgmt_ip_method: UseLoopBack` in stage 04) |
| `dnac_version mismatch` | SDK version exceeds appliance version | Set `catc_version: "2.3.7.9"` in `inventory.yml` (`dnac_version` is derived from it) |
| TLS errors | Self-signed certificate | Set `catc_verify: false` in `inventory.yml` for lab environments (`dnac_verify` is derived from it) |
| Assignment succeeds but device not in site | CatC propagation delay | Wait 30–60 seconds and refresh the CatC inventory view |
