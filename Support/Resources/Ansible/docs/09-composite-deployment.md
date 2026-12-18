# 09 — Cisco Catalyst Center: Composite Template Deployment

> **Playbook:** [`playbooks/09_deploy_composite_template.yml`](../playbooks/09_deploy_composite_template.yml)  
> **Role:** [`roles/composite_deployment/`](../roles/composite_deployment/) — `tasks/main.yml`, included `tasks/deploy_entry.yml`, tunables in `defaults/main.yml`  
> **Shared role:** [`roles/catc_common/`](../roles/catc_common/) — loads and validates `settings.json`  
> **Modules:** `ansible.builtin.uri` (all REST calls: auth, template query, device lookup, **deploy**, task polling)  
> **API Endpoints:**  
> &nbsp;&nbsp;`POST /dna/system/api/v1/auth/token` — obtain short-lived JWT  
> &nbsp;&nbsp;`POST /dna/intent/api/v2/template-programmer/template/deploy` — deploy composite template (direct REST via `ansible.builtin.uri` — see [Why not the Ansible module?](#why-not-the-ansible-module))  
> &nbsp;&nbsp;`GET  /dna/intent/api/v1/template-programmer/template?projectNames={name}` — list all templates in project (resolve latest version UUID)  
> &nbsp;&nbsp;`GET  /dna/intent/api/v1/template-programmer/template/{templateId}` — fetch composite template detail (extract member templates)  
> &nbsp;&nbsp;`GET  /dna/intent/api/v1/network-device?managementIpAddress={ip}` — resolve device UUID and hostname per target IP  
> &nbsp;&nbsp;`GET  /dna/intent/api/v1/task/{taskId}` — poll async deploy task per device until `endTime` set or `isError=true`; `progress` field contains `failureReason` (authoritative push result)  
> **Minimum Catalyst Center version:** 2.3.7.6  
> **Minimum Ansible version:** 2.15  
> **Authors:** Igor Manassypov — Systems Engineer (imanassy@cisco.com)  
> **Copyright © 2024–2026 Cisco Systems, Inc. All rights reserved.**

---

## Table of Contents

1. [Overview](#overview)
   - [What it does](#what-it-does)
   - [What makes composite deployment different](#what-makes-composite-deployment-different)
   - [Logical Flow](#logical-flow)
2. [Prerequisites](#prerequisites)
3. [Directory Structure](#directory-structure)
4. [Installation](#installation)
5. [Configuration](#configuration)
   - [Inventory](#inventory)
   - [Vault (Credentials)](#vault-credentials)
6. [Input Data Structure — `settings.json`](#input-data-structure--settingsjson)
   - [Top-Level Schema](#top-level-schema)
   - [The `DayNTemplateNames` Block](#the-dayntemplatenames-block)
   - [Full Example](#full-example)
7. [How It Works](#how-it-works)
   - [Architecture Overview](#architecture-overview)
   - [Main Playbook Walkthrough](#main-playbook-walkthrough)
     - [Step 1: Load and Validate Input Data](#step-1-load-and-validate-input-data)
     - [Step 2: Build Deploy Entries](#step-2-build-deploy-entries)
     - [Step 3: Authenticate to Catalyst Center](#step-3-authenticate-to-catalyst-center)
     - [Step 4: Process Each Deployment](#step-4-process-each-deployment)
   - [Per-Template Task Walkthrough — `roles/composite_deployment/tasks/deploy_entry.yml`](#per-template-task-walkthrough--rolescomposite_deploymenttasksdeploy_entryyml)
     - [Step A: Fetch All Project Templates with Version IDs](#step-a-fetch-all-project-templates-with-version-ids)
     - [Step B: Template Detail Fetch (containingTemplates)](#step-b-template-detail-fetch-containingtemplates)
     - [Step C: Device UUID Resolution](#step-c-device-uuid-resolution)
     - [Step D: Build `memberTemplateDeploymentInfo`](#step-d-build-membertemplatedeploymentinfo)
     - [Step E: Deploy via REST API (`ansible.builtin.uri`)](#step-e-deploy-via-rest-api-ansiblebuiltinuri)
     - [Step F: Poll Async Task Status](#step-f-poll-async-task-status-per-device)
     - [Step F2: Extract Deployment Result from Task Progress](#step-f2-extract-deployment-result-from-task-progress)
     - [Step G: Summary and Error Propagation](#step-g-summary-and-error-propagation)
8. [Data Transformation Reference](#data-transformation-reference)
9. [Composite Deploy Payload Reference](#composite-deploy-payload-reference)
10. [How CatC Template Version IDs Work](#how-catc-template-version-ids-work)
11. [Per-Member Template Parameters](#per-member-template-parameters)
12. [Running the Playbook](#running-the-playbook)
13. [Debug Mode](#debug-mode)
14. [Expected Output](#expected-output)
15. [Playbook Ordering Dependency](#playbook-ordering-dependency)
16. [Troubleshooting](#troubleshooting)

---

## Overview

This playbook deploys **composite Day-N templates** to managed devices in Cisco Catalyst Center. A composite template is a single deployable unit that bundles multiple child (member) templates, allowing a full device configuration stack — VRF definitions, loopbacks, overlay, NVE, multicast, and more — to be pushed atomically in one operation.

The playbook is data-driven: it reads the same `settings.json` file used across the entire automation suite, extracts every `DayNTemplateNames` entry marked `DeployTemplate: true`, resolves all required UUIDs from Catalyst Center via REST, and deploys using the v2 template deploy API.

### What it does

| Action | Mechanism |
|--------|-----------|
| Loads and validates input JSON | `lookup('file', path) | from_json` + Jinja2 filters |
| Extracts deploy entries from `DayNTemplateNames` | `set_fact` with Jinja2 loop |
| Authenticates once for REST calls | `ansible.builtin.uri` — `POST /v1/auth/token` |
| Resolves template version UUIDs and member lists | `GET /v1/template-programmer/template?projectNames=<p>` + `GET /v1/template-programmer/template/<id>` |
| Resolves device UUIDs from management IPs | `GET /v1/network-device?managementIpAddress=<ip>` |
| Builds composite deploy payload | `set_fact` — constructs `memberTemplateDeploymentInfo` |
| Deploys composite template | `ansible.builtin.uri` — direct `POST /v2/template-programmer/template/deploy` with `copyingConfig: true` |
| Polls async task to completion | `ansible.builtin.uri` with `until` + `retries` |
| Extracts deployment push result from task progress | `set_fact` — regex-parses `failureReason` from task `progress` field (empty = SUCCESS; a task still running when polling stops is recorded as a timeout) |
| Stops the play if any device failed or timed out | `ansible.builtin.fail` — one check after the summary table |

> [!IMPORTANT]
> **Why this step is necessary after 08 ([Provision Devices](08-provision-devices.md)):**
> The SDA `provisionDevices` API (stage 08) pushes site-level network settings (NTP, DNS, SNMP, AAA, etc.) and creates the internal CatC provisioning record — but it does **not** apply any CLI templates. Day-N Jinja2/CLI templates (VRFs, loopbacks, overlay, NVE, multicast, etc.) are only pushed to the device through the template deployment API. This playbook is the step that actually applies that full CLI configuration stack to each managed device.

### What makes composite deployment different

Unlike a regular (non-composite) template deployment — where a single template and a flat set of parameters are pushed — a composite deployment requires that each **member template** inside the composite carry its own `targetInfo` and parameter set. This is reflected in the `memberTemplateDeploymentInfo` structure of the v2 API payload.

Catalyst Center resolves the composite template's member list at deploy time, so the caller must:
1. Know the composite template's committed `templateId` and its origin `mainTemplateId`.
2. Know each member template's committed `templateId` and origin `mainTemplateId`.
3. Provide per-member `targetInfo` entries with device UUIDs (not IPs).

This playbook automates all three lookups so the operator only needs to specify human-readable names and IP addresses in `settings.json`.

## API Endpoints and Modules Summary

### Modules Summary

| Collection | Module | Purpose in this playbook | Module Docs |
|---|---|---|---|
| ansible.builtin | uri | Handles all CatC REST interactions: auth, template lookups, deploy submit, and task polling | ansible-core: [uri](https://docs.ansible.com/ansible/latest/collections/ansible/builtin/uri_module.html) |

### Endpoint Summary by Phase

| Phase | HTTP | Endpoint | Why it is used | API Docs |
|---|---|---|---|---|
| Auth | POST | /dna/system/api/v1/auth/token | Obtain JWT used by all deployment REST calls | CatC 2.3.7.9: [Authentication](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/authentication) |
| Project template list | GET | /dna/intent/api/v1/template-programmer/template?projectNames={name} | Resolve latest template version UUIDs in project scope | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Template detail | GET | /dna/intent/api/v1/template-programmer/template/{templateId} | Extract containingTemplates and member metadata | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Device UUID lookup | GET | /dna/intent/api/v1/network-device?managementIpAddress={ip} | Resolve deployment targets by management IP | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Composite deploy | POST | /dna/intent/api/v2/template-programmer/template/deploy | Submit composite deployment request with memberTemplateDeploymentInfo | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Async task polling | GET | /dna/intent/api/v1/task/{taskId} | Monitor completion and parse progress/failureReason | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |

### Notes

- Composite deployment uses direct REST instead of the Ansible module path for deterministic payload control.
- Deployment success/failure is derived from async task progress, not only initial POST response.


### Logical Flow

The diagram below shows every decision point and state transition from startup to completion:

![Logical Flow](diagrams/09-composite-deployment-logical-flow.png)

> Source: [`diagrams/09-composite-deployment-logical-flow.drawio`](diagrams/09-composite-deployment-logical-flow.drawio). Edit it in draw.io, then re-export the PNG from `docs/`: `drawio --export --format png --scale 2 --border 0 --output diagrams/09-composite-deployment-logical-flow.png diagrams/09-composite-deployment-logical-flow.drawio`

---

## Prerequisites

| Requirement | Version / Notes |
|-------------|----------------|
| Ansible | >= 2.15 |
| Python | >= 3.9 |
| `dnacentersdk` | >= 2.11.0 |
| `cisco.dnac` collection | 6.46.0 |
| Cisco Catalyst Center | >= 2.3.7.6 |
| Composite template | Must already exist in CatC with member templates attached (run stage 06 first) |
| Target devices | Must be discovered and managed in CatC (run stages 04 and 05 first) |

---

## Directory Structure

Stage 09 files inside the shared Ansible project:

```
Support/Resources/Ansible/
├── ansible.cfg                         # Shared: inventory, roles_path, vault_password_file=~/.vault_pass
├── inventory.yml                       # Shared: CatC connection (catc_*, derived dnac_*) + input file path
├── requirements.txt                    # Shared Python pip dependencies
├── requirements.yml                    # Shared Ansible Galaxy collection dependencies
├── group_vars/
│   └── all/
│       ├── vault.yml                   # Shared Ansible Vault encrypted credentials (git-ignored)
│       └── vault.yml.example           # Plain-text credential template
├── playbooks/
│   └── 09_deploy_composite_template.yml  # Playbook: module_defaults + roles
├── roles/
│   ├── catc_common/                    # Shared: resolve, load and validate settings.json (Step 1)
│   │   └── tasks/
│   │       ├── main.yml
│   │       └── load_settings.yml
│   └── composite_deployment/
│       ├── defaults/
│       │   └── main.yml                # Deploy variables: force_push_template, member_template_params, polling
│       └── tasks/
│           ├── main.yml                # Steps 2–4
│           └── deploy_entry.yml        # Per-template included task file
└── docs/
    ├── 09-composite-deployment.md      # This document
    └── diagrams/
        ├── 09-composite-deployment-logical-flow.drawio  # draw.io source — edit in draw.io, then re-export the PNG
        └── 09-composite-deployment-logical-flow.png  # Rendered flowchart (referenced by this doc)
```

Links: [ansible.cfg](../ansible.cfg) · [inventory.yml](../inventory.yml) · [vault.yml.example](../group_vars/all/vault.yml.example) · [requirements.txt](../requirements.txt) · [requirements.yml](../requirements.yml) · [09_deploy_composite_template.yml](../playbooks/09_deploy_composite_template.yml) · [catc_common/tasks/load_settings.yml](../roles/catc_common/tasks/load_settings.yml) · [composite_deployment/defaults/main.yml](../roles/composite_deployment/defaults/main.yml) · [composite_deployment/tasks/main.yml](../roles/composite_deployment/tasks/main.yml) · [deploy_entry.yml](../roles/composite_deployment/tasks/deploy_entry.yml)

Input data comes from the shared `settings.json` in the project tree:

```
Projects/
└── BGP_EVPN/
    └── Settings/
        └── settings.json        # Site hierarchy + device list + template deploy data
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

### 2. Install Ansible collections

```bash
ansible-galaxy collection install -r requirements.yml
```

### 3. Set up the vault password file

The shared `ansible.cfg` reads the vault password from `~/.vault_pass`. If it does not exist yet:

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

      # Input file
      settings_json_path: "../../../Projects/BGP_EVPN/Settings/settings.json"
```

### Role defaults

**File:** [`roles/composite_deployment/defaults/main.yml`](../roles/composite_deployment/defaults/main.yml) (override in `inventory.yml` or with `-e`)

```yaml
# Deploy behaviour
force_push_template: true

# Per-member template parameter overrides (keyed by template name)
member_template_params: {}

# Async task polling
task_poll_retries: 36
task_poll_delay: 5

# GitOps (gitops-run.sh): deploy only to these hostnames ([] = every target)
composite_deploy_limit_hostnames: []
```

| Variable | Where | Purpose | Default |
|----------|-------|---------|---------|
| `settings_json_path` | `inventory.yml` | Path to the `settings.json` input file — absolute, or relative to `Support/Resources/Ansible`; resolved by the `catc_common` role | `../../../Projects/BGP_EVPN/Settings/settings.json` |
| `force_push_template` | role defaults | When `true`, each member template is pushed even if the device appears in-sync with it (the top-level deploy request always sends `forcePushTemplate: true`) | `true` |
| `member_template_params` | role defaults | Dict of per-member template parameter overrides keyed by template name | `{}` |
| `task_poll_retries` | role defaults | Maximum number of task status polls after submitting a deploy request | `36` |
| `task_poll_delay` | role defaults | Seconds to wait between each status poll | `5` |
| `composite_deploy_limit_hostnames` | role defaults | Deploy only to devices with these hostnames (compared without regard to case). [`gitops-run.sh`](../gitops/README.md) sets it to the devices the Cisco Workflows GitOps Dispatcher names: the devices a data-model change affects. An entry with no listed device deploys nothing. | `[]` (every target) |

> **Tip:** With the defaults, the playbook will poll for up to `36 × 5 = 180 seconds` (3 minutes) before timing out a deployment task.

### Vault (Credentials)

All playbooks share one vault, `group_vars/all/vault.yml`, which Ansible loads automatically. Set it up once (skip this if you already created it for another stage):

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
cp group_vars/all/vault.yml.example group_vars/all/vault.yml
# edit the placeholder values
ansible-vault encrypt group_vars/all/vault.yml
head -1 group_vars/all/vault.yml   # Expect: $ANSIBLE_VAULT;1.1;AES256
```

Keys used by this stage (from [`group_vars/all/vault.yml.example`](../group_vars/all/vault.yml.example)). `inventory.yml` maps them to `dnac_username` / `dnac_password`:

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
      "network_profile": {
        "profile_name":     "<profile name>",
        "DayNTemplateNames": [ ... ]
      }
    }
  ]
}
```

This playbook processes only entries where `network_profile.DayNTemplateNames` contains at least one element with `DeployTemplate: true` and a non-null `TemplateName`. All other keys are safely ignored.

### The `DayNTemplateNames` Block

Located at `entry.network_profile.DayNTemplateNames`, each element describes one composite template deployment target:

```json
"DayNTemplateNames": [
  {
    "TemplateName":   "<template name in CatC>",
    "TemplateTag":    "<tag — informational only>",
    "Project":        "<CatC project name that owns the template>",
    "TemplateTarget": ["<ip1>", "<ip2>", "..."],
    "DeployTemplate": true
  }
]
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `TemplateName` | string | **Yes** | Exact name of the composite template in Catalyst Center Template Editor. Must be non-null when `DeployTemplate: true`. |
| `Project` | string | **Yes** | Exact name of the CatC project that contains the template. Used to list the project's templates (`?projectNames=`) and find the template UUIDs. |
| `TemplateTarget` | list of strings | **Yes** | Management IP addresses of the target devices. Each IP is resolved to a device UUID for use in `targetInfo`. |
| `DeployTemplate` | boolean | **Yes** | Set `true` to include this entry in the deployment run. Set `false` or `null` to skip. |
| `TemplateTag` | string | No | Informational label. Copied into the deploy entry as `template_tag`, but not shown in the deploy summary or sent to CatC. |

> **Note:** Only entries where both `DeployTemplate` is `true` **and** `TemplateName` is non-null are processed. Entries with `DeployTemplate: false`, `DeployTemplate: null`, or a null `TemplateName` are silently skipped.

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

In this example, one deployment is submitted: composite template `BGP-EVPN-BUILD.j2` from project `Building P0` is deployed to all six devices on Floor 1. The site path `Global/PODS/POD 0/Building P0/Floor 1` is reconstructed from the split hierarchy fields.

---

## How It Works

### Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  playbooks/09_deploy_composite_template.yml (Main Playbook)                 │
│                                                                             │
│  ┌──────────────────────────────────────────────────────────────────────┐   │
│  │ Step 1 — Load Input (catc_common role)                               │   │
│  │   lookup('file') → from_json → assert                               │   │
│  │   settings.json → settings_data                                      │   │
│  └──────────────────────────────────────────────────────────────────────┘   │
│                                  │                                          │
│  ┌──────────────────────────────────────────────────────────────────────┐   │
│  │ Step 2 — Build Deploy Entries                                        │   │
│  │   Iterate settings_data.project                                      │   │
│  │   Reconstruct site path from HierarchyParent/Area/Bldg/Floor        │   │
│  │   Filter: network_profile.DayNTemplateNames[].DeployTemplate==true  │   │
│  │           network_profile.DayNTemplateNames[].TemplateName not null  │   │
│  │   Output: _deploy_entries[]                                          │   │
│  │     { site, template_name, project_name,                            │   │
│  │       template_target[], template_tag }                              │   │
│  └──────────────────────────────────────────────────────────────────────┘   │
│                                  │                                          │
│  ┌──────────────────────────────────────────────────────────────────────┐   │
│  │ Step 3 — Authenticate                                                │   │
│  │   POST /dna/system/api/v1/auth/token → _catc_token (JWT)            │   │
│  └──────────────────────────────────────────────────────────────────────┘   │
│                                  │                                          │
│  ┌──────────────────────────────────────────────────────────────────────┐   │
│  │ Step 4 — Loop: include_tasks deploy_entry.yml                        │   │
│  │   One iteration per _deploy_entries[] item                           │   │
│  └──────────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────────┘
                                   │
                    ┌──────────────┘
                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│  roles/composite_deployment/tasks/deploy_entry.yml (once per entry)         │
│                                                                             │
│  Step A ─ GET /v1/template-programmer/template?projectNames=<project>      │
│           └─ Build _template_version_map: name → { rootId, versionId }    │
│                                                                             │
│  Step B ─ GET /v1/template-programmer/template/<rootId>                    │
│           └─ Extract containingTemplates[] (IDs from Step A map)           │
│                                                                             │
│  Step C ─ GET /v1/network-device?managementIpAddress=<ip>  (per target IP) │
│           └─ Build _device_uuid_map: { ip → { uuid, hostname } }           │
│                                                                             │
│  Step D ─ Build memberTemplateDeploymentInfo[]                             │
│           └─ One entry per member template × all device UUIDs             │
│                                                                             │
│  Step E ─ ansible.builtin.uri (loop per device)                           │
│           └─ POST /v2/template-programmer/template/deploy                  │
│              with copyingConfig: true (required to push config to devices) │
│              → _deploy_task_ids[] (one taskId per device)                  │
│                                                                             │
│  Step F ─ Poll GET /v1/task/<taskId>  (loop per device taskId)             │
│           └─ until endTime is defined OR isError == true                   │
│                                                                             │
│  Step F2─ set_fact: regex-extract deploymentId + failureReason from        │
│           task progress field                                               │
│           └─ empty failureReason → SUCCESS; non-empty → FAILURE            │
│              still running when polling stopped → timeout reason           │
│                                                                             │
│  Step G ─ Summary table, then one fail task if any device had a            │
│           deploy call error, isError, failureReason or timeout             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

### Main Playbook Walkthrough

#### Step 1: Load and Validate Input Data

The shared `catc_common` role ([`roles/catc_common/tasks/load_settings.yml`](../roles/catc_common/tasks/load_settings.yml)) runs before the `composite_deployment` role. It checks that `settings_json_path` is set, resolves the path to absolute (relative paths from `Support/Resources/Ansible`), then a single `set_fact` reads and parses the file:

```yaml
- name: Load settings JSON
  ansible.builtin.set_fact:  # noqa: var-naming[no-role-prefix]
    settings_data: "{{ lookup('ansible.builtin.file', catc_common_settings_path) | from_json }}"
```

`lookup('file', ...)` reads the file from the controller filesystem and returns raw text; `from_json` parses it into a native Ansible dict. An `assert` task validates that `settings_data.project` is non-empty before any network calls are made.

#### Step 2: Build Deploy Entries

Iterates every site entry and every `network_profile.DayNTemplateNames` element. Only entries satisfying both conditions are collected:

- `tpl.DeployTemplate` is truthy
- `tpl.TemplateName` is not `none`

```yaml
_deploy_entries:
  - site:            "Global/PODS/POD 0/Building P0/Floor 1"  # reconstructed from split hierarchy fields
    template_name:   "BGP-EVPN-BUILD.j2"
    project_name:    "Building P0"
    template_target: ["198.19.1.1", "198.19.1.2", "198.19.1.3",
                      "198.19.1.4", "198.19.1.5", "198.19.1.6"]
    template_tag:    "DEMO"
```

An `assert` task validates that at least one entry was collected; the playbook fails fast with an informative message if `settings.json` contains no qualifying entries.

#### Step 3: Authenticate to Catalyst Center

A single `POST /dna/system/api/v1/auth/token` call exchanges the vault credentials for a short-lived JWT. The token is stored as `_catc_token` and passed as the `X-Auth-Token` header in all subsequent REST calls made inside `roles/composite_deployment/tasks/deploy_entry.yml`.

```yaml
- name: Authenticate to Catalyst Center
  ansible.builtin.uri:
    url: "https://{{ dnac_host }}:{{ dnac_port }}/dna/system/api/v1/auth/token"
    method: POST
    user: "{{ dnac_username }}"
    password: "{{ dnac_password }}"
    force_basic_auth: true
    validate_certs: "{{ dnac_verify }}"
    status_code: 200
  register: _auth_result
  no_log: true
```

> `no_log: true` is set on the authentication task and the token-storage task to prevent credentials from appearing in Ansible output or log files.

#### Step 4: Process Each Deployment

```yaml
- name: Process composite template deployment for each entry
  ansible.builtin.include_tasks: deploy_entry.yml
  loop: "{{ _deploy_entries }}"
  loop_control:
    loop_var: deploy_entry
    label: "{{ deploy_entry.template_name }} → {{ deploy_entry.site }}"
```

`include_tasks` is used (not `import_tasks`) so that each iteration runs in the loop scope and has full access to the `deploy_entry` loop variable. The custom `loop_var` name prevents collision with Ansible's default `item` in nested loops.

---

### Per-Template Task Walkthrough — `roles/composite_deployment/tasks/deploy_entry.yml`

Each iteration of the main loop executes all steps in this file for one composite template deploy entry.

#### Step A: Fetch All Project Templates with Version IDs

**Purpose:** Retrieve the complete flat template list for the project using the template-programmer template endpoint, which — unlike the project endpoint — includes `versionsInfo` per template. The entry with the highest `versionTime` in `versionsInfo` is the **latest committed version UUID**, which is required by the CatC v2 deploy API.

> **⚠️ CatC returns `versionsInfo` in random order — not chronological.** The playbook sorts the array by `versionTime` (Unix milliseconds) descending and selects the highest value as the latest version. Using `versionsInfo[0]` directly would select an arbitrary — often stale — snapshot.

> **Why not the project endpoint?** `GET /template-programmer/project?name=` returns a `templates[]` array with only root `templateId` values and no `versionsInfo`. The v2 deploy API requires version-level UUIDs (`templateId` = version UUID, `mainTemplateId` = root UUID). Using root UUIDs as `templateId` causes the deploy to be accepted silently but may push stale configurations.

```
GET /dna/intent/api/v1/template-programmer/template?projectNames=<project_name>
```

**Response shape (simplified):**

```json
[
  {
    "name":         "BGP-EVPN-BUILD.j2",
    "templateId":   "2cbdc2f3-3a44-44bc-a8df-b3d76a410c60",
    "versionsInfo": [
      { "id": "a1b2c3d4-...",                          "versionTime": 1774400000000 },
      { "id": "5d4f4fa7-b6fa-4d2a-b4ff-f00d08419665", "versionTime": 1774409236083 }
    ]
  },
  {
    "name":         "FABRIC-VRF.j2",
    "templateId":   "faa53970-0521-44c1-ab49-9a2d92609c61",
    "versionsInfo": [
      { "id": "38d90128-e9dc-4c10-aee0-fb00c0c3e60b", "versionTime": 1774409172589 }
    ]
  }
]
```

`versionsInfo` is returned in **random order** by CatC. The playbook sorts it by `versionTime` descending and selects the entry with the highest timestamp as the latest committed version. The result is stored in a lookup map:

```yaml
_template_version_map:
  "BGP-EVPN-BUILD.j2":
    rootId:    "2cbdc2f3-3a44-44bc-a8df-b3d76a410c60"   # tpl.templateId
    versionId: "5d4f4fa7-b6fa-4d2a-b4ff-f00d08419665"   # max(versionsInfo, key=versionTime).id
  "FABRIC-VRF.j2":
    rootId:    "faa53970-0521-44c1-ab49-9a2d92609c61"
    versionId: "38d90128-e9dc-4c10-aee0-fb00c0c3e60b"
  ...
```

If a template has no `versionsInfo` (i.e., has never been committed to CatC), `versionId` falls back gracefully to the root `templateId`. An `assert` task fails immediately with a list of available template names if the requested composite template is not found in the map.

**CatC template ID concepts — for beginners:**

| ID type | Source field | Description |
|---------|-------------|-------------|
| Root UUID | `templateId` | Permanent identifier assigned when the template is first created. Never changes across commits. |
| Version UUID | `max(versionsInfo, key=versionTime).id` | UUID of the latest committed snapshot. `versionsInfo` is returned in random order — sort by `versionTime` descending and take the first element. Changes each time you commit a new version. **This is what the v2 deploy API requires as `templateId`.** |
| Main template ID | Root UUID | The `mainTemplateId` field in the deploy payload. CatC uses it for internal version tracking. |

#### Step B: Template Detail Fetch (containingTemplates)

**Purpose:** Retrieve the full composite template object to extract its `containingTemplates` array — the list of every member template attached to the composite. The composite's version and root UUIDs were already resolved in Step A and are sourced from `_template_version_map`; this call only provides the member template list.

```
GET /dna/intent/api/v1/template-programmer/template/<rootId>
```

**Key fields in the detail response:**

```json
{
  "id":        "2cbdc2f3-3a44-44bc-a8df-b3d76a410c60",
  "name":      "BGP-EVPN-BUILD.j2",
  "composite": true,
  "containingTemplates": [
    { "id": "c78c41ee-...", "templateId": "faa53970-...", "name": "FABRIC-VRF.j2" },
    { "id": "e5f25f18-...", "templateId": "3acc1310-...", "name": "FABRIC-LOOPBACKS.j2" },
    { "id": "...",          "templateId": "...",          "name": "FABRIC-NVE.j2" }
  ]
}
```

> **Note:** `containingTemplates` entries carry only root UUIDs (`templateId`). The version UUID for each member is resolved in Step D using the `_template_version_map` built in Step A.

**Variable extraction:**

| Variable | Source | Description |
|----------|--------|-------------|
| `_composite_raw_id` | `_template_version_map[name].rootId` (Step A) | Composite root UUID — used in the URL of this detail call |
| `_composite_template_id` | `_template_version_map[name].versionId` (Step A) | Latest committed composite version UUID — used as `templateId` in the deploy payload |
| `_composite_main_id` | `_template_version_map[name].rootId` (Step A) | Composite root UUID — used as `mainTemplateId` in the deploy payload |
| `_member_templates` | `containingTemplates` (this step) | List of member template objects; `name` field used to look up version IDs in Step D |

> **Important:** An `assert` validates that `containingTemplates` is non-empty. If the composite template in CatC has no members attached, the deploy payload would be malformed — the assert fails fast with a clear message before any deploy attempt is made.

#### Step C: Device UUID Resolution

**Purpose:** Resolve each management IP address in `deploy_entry.template_target` to its CatC device UUID and hostname. The deploy API requires UUIDs — not IPs — in the `targetInfo` entries.

```
GET /dna/intent/api/v1/network-device?managementIpAddress=<ip>
```

The task loops over every IP in `template_target`, one at a time (via Ansible loop), then assembles the results into a lookup map:

```yaml
_device_uuid_map:
  "198.19.1.1": { uuid: "28c35a52-db7d-409c-81e2-ecb3849dc310", hostname: "Leaf01" }
  "198.19.1.2": { uuid: "9f4e2a18-1b3c-47d5-8e6f-cd2345678901", hostname: "Leaf02" }
  ...
```

An `assert` validates that every IP in `template_target` resolved successfully. The playbook fails with the unresolved IP address in the error message if any device is not found.

#### Step D: Build `memberTemplateDeploymentInfo`

**Purpose:** Construct the `memberTemplateDeploymentInfo` array — the core of the v2 composite deploy payload. Each element describes one member template and its target devices, along with the parameters to inject. Member template version UUIDs are sourced from the `_template_version_map` built in Step A.

**Structure produced:**

```yaml
_member_deployment_info:
  - templateId:        "<member_version_uuid>"         # from _template_version_map[name].versionId
    mainTemplateId:    "<member_root_uuid>"             # from _template_version_map[name].rootId
    forcePushTemplate: true                             # from force_push_template (role default true)
    copyingConfig:     true                             # required by CatC v2 deploy API
    isComposite:       false
    targetInfo:                                         # one entry per resolved target device
      - id:             "28c35a52-db7d-409c-81e2-ecb3849dc310"   # device UUID
        hostName:       "Leaf01"
        type:           "MANAGED_DEVICE_UUID"
        params:         {}                              # from member_template_params
        resourceParams:
          - { type: "MANAGED_DEVICE_UUID", scope: "RUNTIME", value: "28c35a52-db7d-409c-81e2-ecb3849dc310" }
      - id:             "9f4e2a18-1b3c-47d5-8e6f-cd2345678901"
        hostName:       "Leaf02"
        type:           "MANAGED_DEVICE_UUID"
        params:         {}
        resourceParams:
          - { type: "MANAGED_DEVICE_UUID", scope: "RUNTIME", value: "9f4e2a18-1b3c-47d5-8e6f-cd2345678901" }
      ...

  - templateId:        "<member2_version_uuid>"
    mainTemplateId:    "<member2_root_uuid>"
    forcePushTemplate: true
    copyingConfig:     true
    isComposite:       false
    targetInfo:                                         # the same devices again
      - ...
```

> **`copyingConfig: true`** must appear at **both** the top level of the deploy payload **and** inside each `memberTemplateDeploymentInfo` entry. This is why the playbook uses `ansible.builtin.uri` instead of the `cisco.dnac.configuration_template_deploy_v2` module — the module cannot send `copyingConfig` at the top level (it silently drops unknown fields). Without this flag, CatC accepts the deploy but **does not push configuration to devices** — it only records the intent.

> **`resourceParams`** holds one entry per device: `{type: MANAGED_DEVICE_UUID, scope: RUNTIME, value: <device UUID>}`. Only `MANAGED_DEVICE_UUID` is sent; `MANAGED_DEVICE_IP` and `MANAGED_DEVICE_HOSTNAME` entries are not.

**Param injection from `member_template_params`:**

Each member template's `params` dict is sourced from the `member_template_params` variable (role default `{}`; a dict keyed by template name). If no entry exists for a given member template name, an empty dict `{}` is used:

```yaml
# inventory.yml override example — pass vrf_name only to FABRIC-VRF.j2
member_template_params:
  "FABRIC-VRF.j2":
    vrf_name: "PROD"
```

> All other member templates in the same composite will receive `params: {}` unless explicitly listed in `member_template_params`.

**Member version UUID resolution:**

Because `containingTemplates` from Step B holds only root UUIDs, the member's version UUID must come from `_template_version_map[member.name].versionId`. If a member template name is not found in the map (unlikely — all templates in the project should be in it), the root UUID is used as a safe fallback.

#### Step E: Deploy via REST API (`ansible.builtin.uri`)

**Purpose:** Submit the fully-assembled composite deploy payload to Catalyst Center via a direct `POST /dna/intent/api/v2/template-programmer/template/deploy` REST call. The playbook sends **one API call per target device**, mirroring the behavior of the CatC UI. Each call carries a single-device `targetInfo` entry.

> **Why `ansible.builtin.uri` instead of the Ansible module?**<a name="why-not-the-ansible-module"></a>
>
> The `cisco.dnac.configuration_template_deploy_v2` module **cannot send `copyingConfig: true`** in the POST body. The module's action plugin maps only six fields (`templateId`, `mainTemplateId`, `isComposite`, `forcePushTemplate`, `targetInfo`, `memberTemplateDeploymentInfo`); `copyingConfig` is silently dropped and never reaches the API. Without `copyingConfig: true`, Catalyst Center accepts the deploy task and records the intent, but **does not actually push configuration to devices**. The direct REST call ensures the full payload — including `copyingConfig` — is sent exactly as required.

> **Why one call per device?** Analysis of a working payload captured from the CatC UX reveals that the UI sends one `POST /v2/.../deploy` request per device, with `targetInfo` containing exactly one entry. Sending all devices in a single call is accepted by the API but results in `NCTP10028` errors when top-level `targetInfo` is misused. The per-device loop is the correct pattern.

> **What does `copyingConfig: true` do?** This field tells Catalyst Center to actually push the rendered configuration to the device via its provisioning workflow (NETCONF/SSH). Without it (or with `copyingConfig: false`), CatC treats the deploy as a **preview / intent-only** operation — the template is rendered and the deployment is recorded, but no configuration is sent to the device. The field must be present at **both** the top level of the payload **and** inside each entry in `memberTemplateDeploymentInfo`.

```yaml
- name: "Deploy composite template | {{ deploy_entry.template_name }}"
  vars:
    _single_target:
      - id: "{{ item.value.uuid }}"
        hostName: "{{ item.value.hostname }}"
        type: "MANAGED_DEVICE_UUID"
        params: {}
        resourceParams:
          - type: "MANAGED_DEVICE_UUID"
            scope: "RUNTIME"
            value: "{{ item.value.uuid }}"
    _single_member_info: >-
      {%- set ns = namespace(result=[]) -%}
      {%- for m in _member_deployment_info -%}
        {%- set entry = m | combine({'targetInfo': [
            m.targetInfo | selectattr('id','equalto', item.value.uuid) | first | default({})
        ]}) -%}
        {%- set ns.result = ns.result + [entry] -%}
      {%- endfor -%}
      {{ ns.result }}
  ansible.builtin.uri:
    url: "https://{{ dnac_host }}:{{ dnac_port }}/dna/intent/api/v2/template-programmer/template/deploy"
    method: POST
    headers:
      X-Auth-Token: "{{ _catc_token }}"
      Content-Type: "application/json"
    validate_certs: "{{ dnac_verify }}"
    body_format: json
    body:
      templateId: "{{ _composite_template_id }}"
      mainTemplateId: "{{ _composite_main_id }}"
      isComposite: true
      forcePushTemplate: true
      copyingConfig: true
      targetInfo: "{{ _single_target }}"
      memberTemplateDeploymentInfo: "{{ _single_member_info }}"
    status_code: [200, 202]
  loop: "{{ _device_uuid_map | dict2items }}"
  loop_control:
    label: "{{ item.key }}"
  register: _deploy_results
  ignore_errors: true
```

**Key payload fields:**

| Field | Value | Purpose |
|-------|-------|---------|
| `templateId` | Latest composite version UUID from `_template_version_map` | Identifies the committed template snapshot to deploy. Must be the version UUID, not the root UUID. |
| `mainTemplateId` | Composite root UUID from `_template_version_map` | CatC internal parent reference. Always the root UUID. |
| `isComposite` | `true` | Signals to CatC that this is a composite deployment |
| `forcePushTemplate` | `true` (fixed in the request) | Bypasses CatC's in-sync check and always pushes config to the device. Each member's `forcePushTemplate` comes from `force_push_template` (role default `true`). |
| `copyingConfig` | `true` | **Critical.** Tells CatC to actually push rendered config to the device. Without this, the deploy is intent-only (no config pushed). Must also appear in each `memberTemplateDeploymentInfo` entry. |
| `targetInfo` | List with exactly one device entry per API call | Non-empty top-level `targetInfo` is required by CatC v2 composite deploy (empty list causes NCTP10028) |
| `memberTemplateDeploymentInfo` | Built in Step D, sliced per device | Per-member deployment spec; each member carries `targetInfo`, params, `copyingConfig: true` |

The URI call uses `ignore_errors: true` so that one failed device does not stop the calls to the others. The next task, `Extract async task IDs from deploy responses`, collects one `{ip, taskId}` pair per successful call, and the fail task in Step G reports every call that returned an error.

#### Step F: Poll Async Task Status (per device)

**Purpose:** The v2 deploy API is asynchronous — it returns immediately with a `taskId`. Because Step E submits one deploy call per device, Step F collects one `taskId` per device and polls each independently until its task reaches a terminal state (completed or errored).

```
GET /dna/intent/api/v1/task/<taskId>
```

```yaml
- name: "Poll async task status | {{ deploy_entry.template_name }}"
  ansible.builtin.uri:
    url: "https://{{ dnac_host }}:{{ dnac_port }}/dna/intent/api/v1/task/{{ item.taskId }}"
    method: GET
    headers:
      X-Auth-Token: "{{ _catc_token }}"
    validate_certs: "{{ dnac_verify }}"
    status_code: 200
  register: _task_poll_results
  loop: "{{ _deploy_task_ids }}"
  loop_control:
    label: "{{ item.ip }} → {{ item.taskId }}"
  until: >-
    (_task_poll_results.json.response | default({})).endTime is defined
    or (_task_poll_results.json.response | default({})).isError | default(false) | bool
  retries: "{{ task_poll_retries | int }}"
  delay: "{{ task_poll_delay | int }}"
  ignore_errors: true
```

`_deploy_task_ids` is a list of `{ip, taskId}` dicts built from the per-device deploy results:

```yaml
_deploy_task_ids:
  - { ip: "198.19.1.1", taskId: "a1b2c3d4-e5f6-7890-abcd-ef1234567890" }
  - { ip: "198.19.1.2", taskId: "b2c3d4e5-f6a7-8901-bcde-f12345678901" }
  ...
```

The `until` condition monitors two terminal signals:
- **`endTime` is defined** — task completed (successfully or with an error recorded in `failureReason`)
- **`isError == true`** — task reported a failure (may appear before `endTime` is set)

Once a task reaches `endTime`, its `progress` field contains the authoritative push result, which Step F2 extracts. If neither signal appears within `task_poll_retries` × `task_poll_delay` seconds (36 × 5 = 180 s with the role defaults), polling stops for that task; `ignore_errors: true` lets the play continue, and Step F2 records the task as timed out.

#### Step F2: Extract Deployment Result from Task Progress

**Purpose:** Parse the authoritative config-push result for each device directly from the task `progress` field returned by Step F. No additional API call is required.

The deployment ID appears in the CatC task `progress` string in one of two formats:

```
Deployment of Composite Template: <id> Member Template: ...
...Template Deployemnt Id: <id> | failureReason: <reason>      (older CatC versions)
```

> Note CatC's own typo: "Deployemnt" (not "Deployment"). The regex matches both formats: `(?:Template Deploy[a-z]+ Id:|Deployment of Composite Template:)`.

An **empty `failureReason`** means the configuration was pushed successfully. A **non-empty value** is the exact error string from CatC, propagated to the Ansible fail task in Step G. If the task reports `isError` but `progress` holds no `failureReason`, the task-level `failureReason` field is used instead. If a task has neither `endTime` nor `isError` (it was still running when polling stopped), its `failureReason` is set to `task did not finish within task_poll_retries x task_poll_delay seconds`.

```yaml
- name: "Extract Template Deployment IDs and failure reasons from task progress | {{ deploy_entry.template_name }}"
  # ── Step F2: Extract deployment result from task progress ─────────────────
  #
  # The CatC v2 Deploy Template API (2.3.7.9) is specified to return deploymentId
  # directly in the POST response body.  On this server the response only includes
  # taskId, so we read the authoritative push result from the task progress field
  # The composite template UUID appears in the progress field as:
  #   "Deployment of Composite Template: <uuid> Member Template: ..."
  # Older CatC versions used "Template Deployemnt Id: <uuid> | failureReason: <reason>"
  # (CatC's own typo: "Deployemnt"). We match both formats. An empty failureReason means SUCCESS.
  #
  # NOTE: CatC returns deploymentId only for the parent composite template, not for each member template.
  # The member templates' deployment status must be inferred from the overall task success/failure and the presence of the
  # member template names in the task progress logs.
  ansible.builtin.set_fact:
    _deployment_status_ids: >-
      {%- set ns = namespace(result=[]) -%}
      {%- for r in (_task_poll_results.results | default([])) -%}
        {%- set resp     = r.json.response | default({}) -%}
        {%- set progress = resp.progress | default('') -%}
        {%- set id_match = progress | regex_search('(?:Template Deploy[a-z]+ Id:|Deployment of Composite Template:) ([a-zA-Z0-9-]+)', '\\1') -%}
        {%- set fr_match = progress | regex_search('\| failureReason: (.*)$', '\\1') -%}
        {%- set did = (id_match | first) if (id_match is not none and id_match | length > 0) else '' -%}
        {%- set fr_from_progress = ((fr_match | first) | trim) if (fr_match is not none and fr_match | length > 0) else '' -%}
        {# If isError=True but progress has no failureReason pattern, fall back to task-level failureReason field #}
        {%- set is_err = resp.isError | default(false) | bool -%}
        {%- set fr = fr_from_progress if fr_from_progress else (resp.failureReason | default('') if is_err else '') -%}
        {# A task with neither endTime nor isError was still running when polling stopped #}
        {%- if resp.endTime is not defined and not is_err -%}
          {%- set fr = 'task did not finish within task_poll_retries x task_poll_delay seconds' -%}
        {%- endif -%}
        {%- set ns.result = ns.result + [{'ip': r.item.ip, 'deploymentId': did, 'failureReason': fr}] -%}
      {%- endfor -%}
      {{ ns.result }}
```

This produces `_deployment_status_ids` — a list of `{ip, deploymentId, failureReason}` dicts:

```yaml
_deployment_status_ids:
  - { ip: "198.19.1.1", deploymentId: "47db17c2-52cd-4d68-bdfe-8cdfe96c2", failureReason: "" }
  - { ip: "198.19.1.2", deploymentId: "073a48d8-b5f2-419e-95e0-01162a2dd", failureReason: "" }
  ...
```

The next task, `Template Deployment IDs and push results`, prints one line per device with its `deploymentId`, `SUCCESS` or `FAILURE`, and the `failureReason`.

> **Why not poll `GET /dna/intent/api/v1/template-programmer/template/deploy/status/{deploymentId}`?**  
> On this CatC version (2.3.7.x), the deployment ID embedded in the task `progress` field has only **9 hex characters** in the final UUID segment (RFC 4122 requires 12). The status endpoint returns `404 NOT_FOUND` for all such truncated IDs. The `failureReason` field in the same `progress` string is the exact equivalent of the status endpoint's `status` field — empty means `SUCCESS` — and requires no second API call or retry loop.

#### Step G: Summary and Error Propagation

`Deployment summary - build table` builds a two-column table for every deployment, and `Deployment summary` prints it. `API errors` shows `YES ✗` if any deploy call failed; each device row shows `✓ SUCCESS` or `✗ FAILURE` followed by its `failureReason`:

```
┌──────────────────┬──────────────────────────────────────────────────────────────────────────┐
│ Template         │ BGP-EVPN-BUILD.j2                                                        │
├──────────────────┼──────────────────────────────────────────────────────────────────────────┤
│ Project          │ Building P0                                                              │
├──────────────────┼──────────────────────────────────────────────────────────────────────────┤
│ Site             │ Global/PODS/POD 0/Building P0/Floor 1                                    │
├──────────────────┼──────────────────────────────────────────────────────────────────────────┤
│ Target devices   │ 198.19.1.1, 198.19.1.2, 198.19.1.3, 198.19.1.4, 198.19.1.5, 198.19.1.6   │
├──────────────────┼──────────────────────────────────────────────────────────────────────────┤
│ API errors       │ none ✓                                                                   │
├──────────────────┼──────────────────────────────────────────────────────────────────────────┤
│ 198.19.1.1       │ ✓ SUCCESS                                                                │
├──────────────────┼──────────────────────────────────────────────────────────────────────────┤
│ 198.19.1.2       │ ✓ SUCCESS                                                                │
├──────────────────┼──────────────────────────────────────────────────────────────────────────┤
│ 198.19.1.3       │ ✓ SUCCESS                                                                │
├──────────────────┼──────────────────────────────────────────────────────────────────────────┤
│ 198.19.1.4       │ ✓ SUCCESS                                                                │
├──────────────────┼──────────────────────────────────────────────────────────────────────────┤
│ 198.19.1.5       │ ✓ SUCCESS                                                                │
├──────────────────┼──────────────────────────────────────────────────────────────────────────┤
│ 198.19.1.6       │ ✓ SUCCESS                                                                │
└──────────────────┴──────────────────────────────────────────────────────────────────────────┘
```

The table is printed for every device first. Then one task, `Fail if any device deployment failed | <template_name>`, stops the play if any device failed. It checks two lists:
1. **Deploy call errors** (`_api_errors`) — the IPs whose deploy call in Step E failed (for example an HTTP error)
2. **Push errors** (`_push_errors`) — the devices in `_deployment_status_ids` with a non-empty `failureReason`: the task reported `isError` or a `failureReason`, or it was still running when polling stopped (the timeout reason from Step F2)

```yaml
- name: "Fail if any device deployment failed | {{ deploy_entry.template_name }}"
  vars:
    _api_errors: "{{ _deploy_results.results | default([]) | selectattr('failed', 'equalto', true) | map(attribute='item.key') | list }}"
    _push_errors: "{{ _deployment_status_ids | default([]) | rejectattr('failureReason', 'equalto', '') | list }}"
  when: _api_errors | length > 0 or _push_errors | length > 0
  ansible.builtin.fail:
    msg: >-
      Composite template {{ deploy_entry.template_name }} was not deployed to every device.
      Deploy call errors: {{ _api_errors | join(', ') if _api_errors else 'none' }}.
      Failed devices: {% for d in _push_errors %}{{ d.ip }} ({{ d.failureReason }}){{ '; ' if not loop.last }}{% else %}none{% endfor %}.
```

The error message lists the failed deploy calls and each failed device IP with its `failureReason`.

---

## Composite Deploy Payload Reference

The structure submitted to `POST /dna/intent/api/v2/template-programmer/template/deploy`.

> **One API call per device.** The CatC v2 composite deploy API expects a single device in `targetInfo` per request. The playbook loops over `_device_uuid_map` and submits one call per managed device, with `targetInfo` containing exactly that device's entry and `memberTemplateDeploymentInfo` filtered to that device's entries only.

```json
{
  "templateId":        "<composite_version_uuid>",
  "mainTemplateId":    "<composite_root_uuid>",
  "isComposite":       true,
  "forcePushTemplate": true,
  "copyingConfig":     true,
  "targetInfo": [
    {
      "id":       "<device_uuid>",
      "hostName": "<device_hostname>",
      "type":     "MANAGED_DEVICE_UUID",
      "params":   {},
      "resourceParams": [
        { "type": "MANAGED_DEVICE_UUID", "scope": "RUNTIME", "value": "<device_uuid>" }
      ]
    }
  ],
  "memberTemplateDeploymentInfo": [
    {
      "templateId":        "<member1_version_uuid>",
      "mainTemplateId":    "<member1_root_uuid>",
      "forcePushTemplate": true,
      "isComposite":       false,
      "copyingConfig":     true,
      "targetInfo": [
        {
          "id":       "<device_uuid>",
          "hostName": "<device_hostname>",
          "type":     "MANAGED_DEVICE_UUID",
          "params":   { "<param_name>": "<param_value>" },
          "resourceParams": [
            { "type": "MANAGED_DEVICE_UUID", "scope": "RUNTIME", "value": "<device_uuid>" }
          ]
        }
      ]
    },
    {
      "templateId":        "<member2_version_uuid>",
      "mainTemplateId":    "<member2_root_uuid>",
      "forcePushTemplate": true,
      "isComposite":       false,
      "copyingConfig":     true,
      "targetInfo": [
        {
          "id":       "<device_uuid>",
          "hostName": "<device_hostname>",
          "type":     "MANAGED_DEVICE_UUID",
          "params":   {},
          "resourceParams": [
            { "type": "MANAGED_DEVICE_UUID", "scope": "RUNTIME", "value": "<device_uuid>" }
          ]
        }
      ]
    }
  ]
}
```

**Field summary:**

| Field | Type | Value | Notes |
|-------|------|-------|-------|
| `templateId` | string | Composite version UUID | From `max(versionsInfo, key=versionTime).id` via `_template_version_map`. NOT the root UUID. |
| `mainTemplateId` | string | Composite root UUID | Permanent template ID. From `templateId` field in the template list response. |
| `isComposite` | bool | `true` | Required for composite deploys |
| `copyingConfig` | bool | `true` | **Critical — top level.** Tells CatC to push rendered config to the device. Without this, deploy is intent-only. |
| `targetInfo[].id` | string | Device UUID | From `GET /network-device?managementIpAddress=`. NOT the management IP. |
| `targetInfo[].type` | string | `"MANAGED_DEVICE_UUID"` | Must be exactly this string |
| `forcePushTemplate` | bool | `true` | Fixed at the top level. Each member's value comes from `force_push_template` (role default `true`). |
| `targetInfo[].resourceParams` | array | 1-entry list | `{type: MANAGED_DEVICE_UUID, scope: RUNTIME, value: <device UUID>}` |
| `memberTemplateDeploymentInfo[].templateId` | string | Member version UUID | From `_template_version_map[member.name].versionId` |
| `memberTemplateDeploymentInfo[].mainTemplateId` | string | Member root UUID | From `_template_version_map[member.name].rootId` |
| `memberTemplateDeploymentInfo[].copyingConfig` | bool | `true` | Required per-member field. Combined with the top-level `copyingConfig`, ensures CatC pushes config to devices. |

---

## How CatC Template Version IDs Work

This section explains a key concept that confused even experienced users: the difference between a template's **root UUID** and its **version UUID**, and why the v2 deploy API requires both.

### Root UUID vs Version UUID

Every template in Catalyst Center is assigned a permanent **root UUID** when it is first created. This ID is visible in the Template Editor URL and in the project/template list API response as `templateId`. It never changes, even as the template is edited and committed multiple times.

Every time you commit a new version of the template in CatC, a new **version UUID** is created and attached to that snapshot. The template list endpoint (`/template-programmer/template?projectNames=`) exposes these as the `versionsInfo` array.

> **⚠️ `versionsInfo` is returned in random order by CatC — not newest-first.** This was confirmed by live API inspection: for a template with 8 versions, the newest (max `versionTime`) was at array index [2], not [0]. The playbook sorts by `versionTime` descending and takes the first result.

```
BGP-EVPN-BUILD.j2
│
├── rootId (permanent):     2cbdc2f3-3a44-44bc-a8df-b3d76a410c60   ← mainTemplateId
│
└── versionsInfo (random order — must sort by versionTime):
    ├── versionTime 1774400000000:  a1b2c3d4-e5f6-7890-abcd-ef1234567890
    └── versionTime 1774409236083:  5d4f4fa7-b6fa-4d2a-b4ff-f00d08419665   ← templateId (latest)
                                                                               max(versionTime)
```

### Why Both Are Required

The v2 composite deploy API requires:

| Payload field | UUID type | Source |
|---------------|-----------|--------|
| `templateId` | **Version UUID** (latest committed) | `max(versionsInfo, key=versionTime).id` from `GET /template-programmer/template?projectNames=` |
| `mainTemplateId` | **Root UUID** (permanent) | `templateId` field from same response |

Sending the root UUID as `templateId` is accepted without error but may result in CatC deploying an older or unexpected version of the template configuration.

### The Two-Endpoint Strategy

This playbook uses two endpoints to gather all required information:

1. **List endpoint** (`?projectNames=`) — provides `versionsInfo` → version UUID for each template. Called once per deployment entry.
2. **Detail endpoint** (`/<rootId>`) — provides `containingTemplates` → list of member names. Called once per composite template.

Member template version UUIDs are also resolved from the list endpoint response (all templates in the project are returned in one call), so no additional per-member API calls are needed.

---

## Per-Member Template Parameters

Template Jinja2 variables for each member template are supplied through the `member_template_params` variable (role default `{}` in `roles/composite_deployment/defaults/main.yml`; override in `inventory.yml` or with `-e`).

**Format:** A dict keyed by the exact template name as it appears in Catalyst Center, with each value being a flat dict of parameter name → value pairs.

**Inventory override example:**

```yaml
member_template_params:
  "FABRIC-VRF.j2":
    vrf_name: "PROD"
    rd_value:  "65001:100"
  "FABRIC-LOOPBACKS.j2":
    loopback_ip: "192.168.100.1"
```

**Runtime override** (useful for CI pipelines or per-run overrides):

```bash
ansible-playbook playbooks/09_deploy_composite_template.yml \
  -e '{"member_template_params": {"FABRIC-VRF.j2": {"vrf_name": "STAGING"}}}'
```

Member templates not listed in `member_template_params` receive `params: {}`. If none of your member templates require explicit parameter injection (for example they all resolve variables from `__device.*` system bindings), leave `member_template_params: {}` (the role default).

---

## Data Transformation Reference

```
settings.json
└── project[]
    └── [n].network_profile.DayNTemplateNames[]    ← filter: DeployTemplate == true AND TemplateName not null
              │
              ▼ Step 2 — set_fact namespace loop
    _deploy_entries[] = [{ site, template_name, project_name, template_target[], template_tag }]
              │
              ▼ Step 3 — POST /dna/system/api/v1/auth/token
    _catc_token  (JWT, no_log: true)
              │
              ▼ Step 4 — include_tasks: deploy_entry.yml (per entry, loop_var: deploy_entry)
    ┌─ Step A: GET /dna/intent/api/v1/template-programmer/template?projectNames=<project>
    │  _template_version_map = { template_name: { versionId, rootId } }
    │  _composite_template_id ← latest committed version UUID  (deploy target)
    │  _composite_main_id     ← permanent root UUID            (mainTemplateId)
    │
    ├─ Step B: GET /dna/intent/api/v1/template-programmer/template/<rootId>
    │  _member_templates[]    ← containingTemplates[] extracted from response
    │
    ├─ Step C: GET /dna/intent/api/v1/network-device?managementIpAddress=<ip>  (per IP)
    │  _device_uuid_map = { ip: { uuid, hostname } }
    │
    ├─ Step D: set_fact — build memberTemplateDeploymentInfo per member × per device
    │  _member_deployment_info[] = [{ templateId, mainTemplateId, targetInfo[], copyingConfig: true }]
    │
    ├─ Step E: ansible.builtin.uri  (ONE call per device)
    │  → POST /dna/intent/api/v2/template-programmer/template/deploy
    │  _deploy_task_ids[] = [{ ip, taskId }]
    │
    ├─ Step F: GET /dna/intent/api/v1/task/{taskId}  (poll until endTime set or isError=true)
    │  F2: _deployment_status_ids[] = [{ ip, deploymentId, failureReason }]
    │
    └─ Step G: summary table, then fail if any device failed or timed out
```

**Before — `DayNTemplateNames[]` (one `settings.json` project entry):**

```json
[
  {
    "TemplateName": "BGP-EVPN-BUILD.j2",
    "Project":      "Building P0",
    "TemplateTarget": ["198.19.1.1","198.19.1.2","198.19.1.3","198.19.1.4","198.19.1.5","198.19.1.6"],
    "TemplateTag":  "DEMO",
    "DeployTemplate": true
  },
  { "TemplateName": null, "Project": null, "TemplateTarget": [], "DeployTemplate": null }
]
```

**After — `_deploy_entries[0]`** (null/false entries filtered out):

```json
{
  "site":            "Global/PODS/POD 0/Building P0/Floor 1",
  "template_name":   "BGP-EVPN-BUILD.j2",
  "project_name":    "Building P0",
  "template_target": ["198.19.1.1","198.19.1.2","198.19.1.3","198.19.1.4","198.19.1.5","198.19.1.6"],
  "template_tag":    "DEMO"
}
```

---

**Before — template API response from `GET /template-programmer/template?projectNames=Building P0` (truncated):**

```json
[{
  "name":         "BGP-EVPN-BUILD.j2",
  "templateId":   "2cbdc2f3-ab12-4567-89cd-ef0123456789",
  "versionsInfo": [
    { "id": "a1b2c3d4-5678-90ab-cdef-012345678901", "versionTime": 1774400000000 },
    { "id": "5d4f4fa7-1234-5678-abcd-ef0123456789", "versionTime": 1774409236083 }
  ]
}]
```

> `templateId` is the **permanent root UUID** used as `mainTemplateId`. The `versionsInfo` entry with the highest `versionTime` is the **latest committed version UUID** used as `templateId` (the deploy target); the array is in random order, so the playbook sorts it rather than taking `versionsInfo[0]`. These two UUIDs are different and both are required in the deploy payload — providing the wrong one silently deploys the wrong version.

**After — `_template_version_map`:**

```json
{
  "BGP-EVPN-BUILD.j2": {
    "versionId": "5d4f4fa7-1234-5678-abcd-ef0123456789",
    "rootId":    "2cbdc2f3-ab12-4567-89cd-ef0123456789"
  }
}
```

---

**Before — device API response from `GET /network-device?managementIpAddress=198.19.1.1`:**

```json
{ "response": [{ "id": "28c35a52-3d4e-5f6a-7b8c-9d0e1f2a3b4c", "hostname": "Leaf01", "managementIpAddress": "198.19.1.1" }] }
```

**After — `_device_uuid_map`:**

```json
{
  "198.19.1.1": { "uuid": "28c35a52-3d4e-5f6a-7b8c-9d0e1f2a3b4c", "hostname": "Leaf01" },
  "198.19.1.2": { "uuid": "39d46b63-4e5f-6a7b-8c9d-0e1f2a3b4c5d", "hostname": "Leaf02" }
}
```

The deploy call is issued **once per device** (not once per template): a single `ansible.builtin.uri` POST per IP carries the full `memberTemplateDeploymentInfo` list for all member templates, keeping the push atomic per device while allowing the task poller to track each device's outcome independently.

---

## Running the Playbook

Run every command from the Ansible root. `ansible.cfg` supplies the inventory and the vault password file.

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
```

**Basic run (all defaults from inventory and role defaults):**

```bash
ansible-playbook playbooks/09_deploy_composite_template.yml
```

**Override the input file:**

```bash
ansible-playbook playbooks/09_deploy_composite_template.yml \
  -e settings_json_path=/absolute/path/to/custom_settings.json
```

**Force-push templates regardless of sync state** (already the role default; the top-level request always sends `forcePushTemplate: true`):

```bash
ansible-playbook playbooks/09_deploy_composite_template.yml \
  -e force_push_template=true
```

**Override member template parameters at runtime:**

```bash
ansible-playbook playbooks/09_deploy_composite_template.yml \
  -e '{"member_template_params": {"FABRIC-VRF.j2": {"vrf_name": "PROD"}}}'
```

**Increase poll timeout for slow deployments:**

```bash
ansible-playbook playbooks/09_deploy_composite_template.yml \
  -e task_poll_retries=60 \
  -e task_poll_delay=10
```

---

## Debug Mode

Stage 09 has no debug tasks. It calls the Catalyst Center REST API with `ansible.builtin.uri`, so `catc_debug` does not change its output. The Step G deployment summary shows the result and any `failureReason` for each device.

---

## Expected Output

A successful run for one composite template across six devices looks like:

```
PLAY [Deploy Composite Templates to Managed Devices from settings.json] *********

TASK [catc_common : Require settings_json_path] ********************************
ok: [catalyst_center]

TASK [catc_common : Resolve settings_json_path to absolute] ********************
ok: [catalyst_center]

TASK [catc_common : Load settings JSON] ****************************************
ok: [catalyst_center]

TASK [catc_common : Validate that project key exists in settings data] *********
ok: [catalyst_center] => Settings data loaded — 1 entries found.

TASK [composite_deployment : Build DayN composite template deploy entries] *****
ok: [catalyst_center]

TASK [composite_deployment : Validate deploy entries exist] ********************
ok: [catalyst_center] => 1 composite deployment(s) to process.

TASK [composite_deployment : Authenticate to Catalyst Center] ******************
ok: [catalyst_center]

TASK [composite_deployment : Store auth token] *********************************
ok: [catalyst_center]

TASK [composite_deployment : Process composite template deployment for each entry] ***
included: .../Support/Resources/Ansible/roles/composite_deployment/tasks/deploy_entry.yml for catalyst_center => (item=BGP-EVPN-BUILD.j2 → Global/PODS/POD 0/Building P0/Floor 1)

TASK [composite_deployment : Fetch all project templates with versionsInfo | BGP-EVPN-BUILD.j2] ******
ok: [catalyst_center]

TASK [composite_deployment : Build template name → version/root ID map | BGP-EVPN-BUILD.j2] **********
ok: [catalyst_center]

TASK [composite_deployment : Assert composite template found | BGP-EVPN-BUILD.j2] ********************
ok: [catalyst_center]

TASK [composite_deployment : Extract composite template root and version IDs | BGP-EVPN-BUILD.j2] ****
ok: [catalyst_center]

TASK [composite_deployment : Fetch composite template detail (containingTemplates) | BGP-EVPN-BUILD.j2] ***
ok: [catalyst_center]

TASK [composite_deployment : Extract member templates list | BGP-EVPN-BUILD.j2] ***
ok: [catalyst_center]

TASK [composite_deployment : Assert member templates are defined | BGP-EVPN-BUILD.j2] ***
ok: [catalyst_center]

TASK [composite_deployment : Resolve device UUIDs for target IPs | BGP-EVPN-BUILD.j2] ****************
ok: [catalyst_center] => (item=198.19.1.1) ...
ok: [catalyst_center] => (item=198.19.1.2) ...
...

TASK [composite_deployment : Build IP → { uuid, hostname } map | BGP-EVPN-BUILD.j2] ***
ok: [catalyst_center]

TASK [composite_deployment : Validate all target IPs resolved to device UUIDs | BGP-EVPN-BUILD.j2] ***
ok: [catalyst_center] => (item=198.19.1.1)
ok: [catalyst_center] => (item=198.19.1.2)
...

TASK [composite_deployment : Build memberTemplateDeploymentInfo | BGP-EVPN-BUILD.j2] *****************
ok: [catalyst_center]

TASK [composite_deployment : Deploy composite template | BGP-EVPN-BUILD.j2] ****
ok: [catalyst_center] => (item=198.19.1.1)
ok: [catalyst_center] => (item=198.19.1.2)
...

TASK [composite_deployment : Extract async task IDs from deploy responses | BGP-EVPN-BUILD.j2] ***
ok: [catalyst_center]

TASK [composite_deployment : Poll async task status | BGP-EVPN-BUILD.j2] *****************************
ok: [catalyst_center] => (item=198.19.1.1 → 019d225d-d9d4-...)
ok: [catalyst_center] => (item=198.19.1.2 → 019d225d-dc4e-...)
...

TASK [composite_deployment : Extract Template Deployment IDs and failure reasons from task progress | BGP-EVPN-BUILD.j2] ***
ok: [catalyst_center]

TASK [composite_deployment : Template Deployment IDs and push results | BGP-EVPN-BUILD.j2] ***
ok: [catalyst_center] =>
  msg:
    - "Device: 198.19.1.1 | deploymentId: 47db17c2-52cd-... | result: SUCCESS | failureReason: "
    - "Device: 198.19.1.2 | deploymentId: 073a48d8-b5f2-... | result: SUCCESS | failureReason: "
    - ...

TASK [composite_deployment : Deployment summary - build table | BGP-EVPN-BUILD.j2] ***
ok: [catalyst_center]

TASK [composite_deployment : Deployment summary | BGP-EVPN-BUILD.j2] *********************************
ok: [catalyst_center] =>
  msg:
    - "┌──────────────────┬──────────────────────────────────────────────────────────────────────────┐"
    - "│ Template         │ BGP-EVPN-BUILD.j2                                                        │"
    - "├──────────────────┼──────────────────────────────────────────────────────────────────────────┤"
    - "│ Project          │ Building P0                                                              │"
    - "├──────────────────┼──────────────────────────────────────────────────────────────────────────┤"
    - "│ Site             │ Global/PODS/POD 0/Building P0/Floor 1                                    │"
    - "├──────────────────┼──────────────────────────────────────────────────────────────────────────┤"
    - "│ Target devices   │ 198.19.1.1, 198.19.1.2, 198.19.1.3, 198.19.1.4, 198.19.1.5, 198.19.1.6   │"
    - ...
    - "└──────────────────┴──────────────────────────────────────────────────────────────────────────┘"

TASK [composite_deployment : Fail if any device deployment failed | BGP-EVPN-BUILD.j2] ***
skipping: [catalyst_center]

PLAY RECAP *********************************************************************
catalyst_center  : ok=27  changed=0  unreachable=0  failed=0  skipped=1
```

> `ansible.builtin.uri` does not report `changed`, so the six deploy calls show as `ok` and the recap shows `changed=0`. A looped task counts once, and the `include_tasks` of `deploy_entry.yml` counts once per deploy entry: `ok=27` covers every task from `Require settings_json_path` to `Deployment summary`. `skipped=1` is the Step G fail check, which runs only when a device failed or timed out.

---

## Playbook Ordering Dependency

This playbook sits at the end of the automation chain. All upstream steps must complete successfully before composite templates can be deployed:

```
01 Site Hierarchy
        │
        ▼
02 Network Settings
        │
        ▼
03 Device Credentials
        │
        ▼
04 Device Discovery
        │
        ▼
05 Assign Devices to Site
        │
        ▼
06 Template GitOps Sync ──→ Templates must exist in CatC as composite
        │                    with member templates attached
        ▼
07 Network Profile
        │
        ▼
08 Provision Devices  ← site-level settings pushed; SDA provisioning record created
        │
        ▼
09 Composite Template Deployment (this playbook)
```

[`playbooks/00_site_deploy.yml`](../playbooks/00_site_deploy.yml) runs stages 01–09 in this order (`ansible-playbook playbooks/00_site_deploy.yml`).

| Dependency | Reason |
|------------|--------|
| [04 Discovery](04-device-discovery.md) | Devices must be in CatC inventory before UUIDs can be resolved |
| [05 Assign to Site](05-assign-to-site.md) | Devices must be at a known site for template scoping |
| [06 Template Sync](06-template-gitops.md) | The composite template and all its member templates must exist in CatC before the project lookup in Step A can succeed |
| [08 Provision Devices](08-provision-devices.md) | Devices must be provisioned to their site before CatC can push Day-N templates onto them |

---

## Troubleshooting

| Symptom | Likely Cause | Resolution |
|---------|-------------|------------|
| `Template '<name>' not found in project '<project>'` | Template name or project name mismatch | Verify the exact names in CatC → Template Editor. Names are case-sensitive. |
| `Composite template has no containingTemplates` | Member templates not attached to composite in CatC | In Template Editor, open the composite and add member templates, then commit. |
| `Device with management IP '<ip>' was not found` | Device not in CatC inventory or wrong IP | Confirm the device is discovered and managed in CatC. Check the IP matches the management IP displayed in Device Inventory. |
| `✗ FAILURE` in the deployment summary / `Fail if any device deployment failed` (`Composite template <name> was not deployed to every device.`) | Config push rejected by the device after CatC accepted the deploy task, or a deploy call returned an error | The `failureReason` for the device was non-empty, or the IP is listed under `Deploy call errors`. Check the exact reason in the Ansible error message and CatC Audit Log under `Provision → Audit Logs`. Common causes: device unreachable during CLi push, commit failure, Jinja2 render error in CatC. |
| `isError: True` / `NCTP10028` in task status | `targetInfo` is empty or not populated at the composite level | Ensure top-level `targetInfo` has at least one device entry. An empty `[]` at the composite level causes this error regardless of member-level `targetInfo`. |
| `isError: True` with template push error on device | Template apply error on device | Check CatC → Provision → Templates history for the specific device error. Common causes: unreachable device, Jinja2 render error, missing parameter. |
| `failureReason` is `task did not finish within task_poll_retries x task_poll_delay seconds` and the play stops at `Fail if any device deployment failed` | CatC is slow to process the deploy; the task was still running when polling stopped | Increase `task_poll_retries` and/or `task_poll_delay` (role defaults; override in `inventory.yml` or with `-e`) to extend the polling window. |
| `assert` fails: no deploy entries found | No `DayNTemplateNames` entries with `DeployTemplate: true` in `settings.json` | Verify at least one entry in `settings.json` has `DeployTemplate: true` and a non-null `TemplateName` and `Project` under `network_profile.DayNTemplateNames`. |
| `401 Unauthorized` from REST calls | Vault credentials incorrect or expired | Verify `catc_username` / `catc_password` with `ansible-vault edit group_vars/all/vault.yml` (`dnac_username` / `dnac_password` are derived from them in `inventory.yml`). |
| `SSL: CERTIFICATE_VERIFY_FAILED` | TLS verification enabled against self-signed cert | Set `catc_verify: false` in `inventory.yml` (`dnac_verify` is derived from it) for lab environments, or add the CatC CA cert to the system trust store for production. |
| Deploy succeeds but stale config is pushed to device | A non-latest `versionsInfo` entry (or the root UUID) was used as `templateId` | The playbook sorts `versionsInfo` by `versionTime` descending to select the latest version. This symptom can also appear if the template list endpoint was accidentally reverted to the project endpoint (which returns no `versionsInfo`). Ensure `roles/composite_deployment/tasks/deploy_entry.yml` uses `sort(attribute='versionTime', reverse=true) \| first` on `versionsInfo`. |
| Deploy succeeds but no config pushed to device | `copyingConfig: true` missing from payload | `copyingConfig` must be present at **both** the top level and inside each `memberTemplateDeploymentInfo` entry. The `cisco.dnac.configuration_template_deploy_v2` module silently drops this field — this is why the playbook uses `ansible.builtin.uri` for the deploy step instead. |
| CatC Audit Log: "Error while deploying provisioning workflow" | Device unreachable during deploy | CatC wraps template pushes in a provisioning workflow. This audit log error means CatC could not reach the device to push config. Verify the device shows as Reachable in CatC Inventory (`Provision → Inventory`) and retry. |
| `NCDP10000: Configuration failed on device … due to unreachability` | Target device not reachable from CatC at deploy time | The device was in CatC inventory but could not be reached via NETCONF/SSH. Check that the device is fully booted, management interface is up, and CatC has a route to the management IP. |
| `resourceParams` error / NCTP payload validation failure | `resourceParams: []` (empty list) in `targetInfo` or member `targetInfo` | The playbook sends one entry per device, `{type: MANAGED_DEVICE_UUID, scope: RUNTIME, value: <device UUID>}`. If you change the payload, keep that entry in both the top-level and the member `targetInfo`. |
