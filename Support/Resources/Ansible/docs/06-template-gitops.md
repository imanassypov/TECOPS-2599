# 06 — Cisco Catalyst Center: Template GitHub Sync

> **Playbook:** [`playbooks/06_sync_templates.yml`](../playbooks/06_sync_templates.yml)  
> **Role:** [`roles/template_gitops/`](../roles/template_gitops/) — `tasks/main.yml`, included `tasks/process_template.yml` and `tasks/process_composite.yml`, tunables in `defaults/main.yml`  
> **Module (CatC):** `cisco.dnac.template_workflow_manager`  
> **Module (GitHub):** `ansible.builtin.uri`  
> **Minimum Catalyst Center version:** 2.3.7.6  
> **Minimum Ansible version:** 2.15  
> **Authors:** Igor Manassypov — Systems Engineer (imanassy@cisco.com)  
> **Copyright © 2024–2026 Cisco Systems, Inc. All rights reserved.**

---

## Table of Contents

1. [Overview](#overview)
2. [Prerequisites](#prerequisites)
3. [Directory Structure](#directory-structure)
4. [Installation](#installation)
5. [Configuration](#configuration)
   - [Inventory Variables](#inventory-variables)
   - [Vault — Encrypted Credentials](#vault--encrypted-credentials)
6. [Repository Layout — What the Playbook Reads](#repository-layout--what-the-playbook-reads)
   - [Template Naming Conventions](#template-naming-conventions)
   - [Composite Definition Files (.yml)](#composite-definition-files-yml)
   - [Cross-Template Includes](#cross-template-includes)
7. [How It Works](#how-it-works)
   - [Logical Flow Diagram](#logical-flow-diagram)
   - [Stage 1 — Pre-flight Checks & Fetch Repository Tree](#stage-1--pre-flight-checks--fetch-repository-tree)
   - [Stage 2 — Fetch File Contents & Commit Metadata](#stage-2--fetch-file-contents--commit-metadata)
   - [Stage 3 — Dynamic Template Ordering](#stage-3--dynamic-template-ordering)
   - [Stage 4 — Build Workflow Configurations](#stage-4--build-workflow-configurations)
   - [Stage 5 — Sync to Catalyst Center](#stage-5--sync-to-catalyst-center)
8. [Task File Reference](#task-file-reference)
   - [process_template.yml](#process_templateyml)
   - [process_composite.yml](#process_compositeyml)
9. [API Payload Reference](#api-payload-reference)
10. [Running the Playbook](#running-the-playbook)
11. [Debug Mode](#debug-mode)
12. [Expected Output](#expected-output)
13. [Playbook Ordering Dependency](#playbook-ordering-dependency)
14. [Troubleshooting](#troubleshooting)

---

## Overview

This playbook implements a **general-purpose GitOps workflow** for Cisco Catalyst Center template management. It can synchronize **any collection of Jinja2 templates** stored in a GitHub repository — simple flat collections, modular libraries, or fully nested composite templates — directly to a Catalyst Center Template Project without requiring a local clone.

Point the playbook at any GitHub repository subfolder containing `.j2` files and it will fetch the content, determine the correct processing order, and sync everything to CatC. No code changes are needed to switch between different template collections.

> **About the BGP EVPN example used throughout this document:**  
> The working example in this playbook is the BGP EVPN template collection in [Projects/BGP_EVPN/DayNTemplates](../../../../Projects/BGP_EVPN/DayNTemplates/) of the [TECOPS-2599 development fork](https://github.com/imanassypov/TECOPS-2599). It is used here because it exercises the full range of playbook capabilities — particularly **composite (nested) templates** where one top-level template wraps an ordered set of member templates, and **cross-template Jinja2 includes** where configuration templates pull in shared data-definition and macro-library files at render time. A simpler flat template collection (just `.j2` files, no `.yml` composite definitions) works identically with zero additional configuration.
>
> **Cisco Live London 2027 only:** [`roles/template_gitops/defaults/main.yml`](../roles/template_gitops/defaults/main.yml) points at this fork (`git_repo_subfolder: "Projects/BGP_EVPN/DayNTemplates"`). Previous editions used the [CatalystCenter-BGP-EVPN-VXLAN](https://github.com/imanassypov/CatalystCenter-BGP-EVPN-VXLAN) repository with subfolder `BGP EVPN`.

### What It Does

| Capability | Description |
|---|---|
| **No local clone** | All content fetched at runtime via the GitHub REST API and raw content URLs |
| **Idempotent sync** | `state: merged` — creates templates that don't exist yet; updates those that have changed |
| **Automatic ordering** | Template processing order derived from composite definitions — no hard-coded lists to maintain |
| **Composite templates** | Builds ordered multi-template composites with full `containing_templates` resolution |
| **Commit summary (unused)** | The last commit's timestamp, message and author are read into a per-template summary (`commit_message`), but it is not sent to CatC. The template description is the fixed text `Template synced from Git <git_repo> repository, branch <git_branch>` |
| **Optional diff headers** | Git patch embedded as Jinja2 comments (`{## ... ##}`) at the top of each template |
| **Private repo support** | Optional `git_token` for authenticated API calls (also raises rate limits from 60 to 5,000/hr) |

---

## API Endpoints and Modules Summary

### Modules Summary

| Platform | Module | Purpose in this playbook | Module Docs |
|---|---|---|---|
| Cisco Catalyst Center | cisco.dnac.template_workflow_manager | Create or update template and composite template objects in CatC | cisco.dnac 6.46.0: [template_workflow_manager](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/template_workflow_manager/) |
| GitHub API | ansible.builtin.uri | Repository verification, branch checks, tree listing, file/commit/diff fetch | ansible-core: [uri](https://docs.ansible.com/ansible/latest/collections/ansible/builtin/uri_module.html) |

### Endpoint Summary by Phase

| Phase | HTTP | Endpoint | Why it is used | API Docs |
|---|---|---|---|---|
| Scheduled-change check (manual runs only) | GET | https://api.github.com/repos/{owner}/{repo}/issues?state=all&labels={label} | Stop while a merged GitOps change waits for its scheduled time (one call per label in `gitops_hold_labels`) | GitHub REST: [Issues API](https://docs.github.com/en/rest/issues/issues) |
| Repository access check | GET | https://api.github.com/repos/{owner}/{repo} | Validate repository exists and token access is valid | GitHub REST: [Repositories API](https://docs.github.com/en/rest/repos/repos) |
| Branch validation | GET | https://api.github.com/repos/{owner}/{repo}/branches/{branch} | Confirm requested branch is available | GitHub REST: [Branches API](https://docs.github.com/en/rest/branches/branches) |
| Tree discovery | GET | https://api.github.com/repos/{owner}/{repo}/git/trees/{branch}?recursive=1 | Enumerate candidate template and composite files | GitHub REST: [Git trees API](https://docs.github.com/en/rest/git/trees) |
| Raw template/composite content | GET | https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{path} | Pull source template text used for CatC sync | GitHub docs: [Raw file URLs](https://docs.github.com/en/repositories/working-with-files/using-files/viewing-and-understanding-files#viewing-or-copying-the-raw-file-content) |
| Commit metadata and diff | GET | https://api.github.com/repos/{owner}/{repo}/commits?... and .../commits/{sha} | Read each template's last commit (its summary is built but not sent to CatC) and, with `include_diff_header`, its diff for the optional diff header | GitHub REST: [Commits API](https://docs.github.com/en/rest/commits/commits) |
| CatC template sync | module-managed | Template-programmer endpoints used by template_workflow_manager | Apply merged template/composite state in target CatC project | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |

### Notes

- GitHub calls are direct uri tasks; Catalyst Center writes are module-managed.
- The section above lists the primary endpoint families used by the workflow stages.

## Prerequisites

| Requirement | Version | Where to Get It |
|---|---|---|
| Python | ≥ 3.9 | [python.org](https://www.python.org) |
| Ansible | ≥ 2.15 | `pip install ansible` |
| `cisco.dnac` Ansible collection | 6.46.0 (tested) | `ansible-galaxy collection install -r requirements.yml` (shared file in the Ansible root) |
| `community.general` collection | not pinned | Same `requirements.yml` |
| `dnacentersdk` Python SDK | ≥ 2.11.0 | `pip install -r requirements.txt` (shared file in the Ansible root) |
| Cisco Catalyst Center | ≥ 2.3.7.6 | — |
| GitHub repository | public or private | — |

---

## Directory Structure

Stage 06 files inside the shared Ansible project. Stage 06 does not use `settings.json` or the `catc_common` role.

```
Support/Resources/Ansible/
├── ansible.cfg                  # Shared: inventory = inventory.yml, roles_path, vault_password_file=~/.vault_pass
├── inventory.yml                # Shared: CatC connection (catc_*, derived dnac_*)
├── requirements.txt             # Shared Python package dependencies
├── requirements.yml             # Shared Ansible Galaxy collection dependencies
├── group_vars/
│   └── all/
│       ├── vault.yml            # Shared encrypted credentials (git-ignored, never commit plain)
│       └── vault.yml.example    # Vault template — safe to commit
├── playbooks/
│   └── 06_sync_templates.yml    # Playbook: module_defaults + role
├── roles/
│   └── template_gitops/
│       ├── defaults/
│       │   └── main.yml         # Git repo, project name and template defaults
│       └── tasks/
│           ├── main.yml               # 5-stage GitOps sync
│           ├── process_template.yml   # Included task: builds one regular template config
│           └── process_composite.yml  # Included task: builds one composite template config
└── docs/
    ├── 06-template-gitops.md    # This file
    └── diagrams/
        ├── 06-template-gitops-logical-flow.drawio  # draw.io source — edit in draw.io, then re-export the PNG
        └── 06-template-gitops-logical-flow.png   # Rendered diagram (embedded below)
```

Links: [ansible.cfg](../ansible.cfg) · [inventory.yml](../inventory.yml) · [vault.yml.example](../group_vars/all/vault.yml.example) · [requirements.txt](../requirements.txt) · [requirements.yml](../requirements.yml) · [06_sync_templates.yml](../playbooks/06_sync_templates.yml) · [template_gitops/defaults/main.yml](../roles/template_gitops/defaults/main.yml) · [template_gitops/tasks/main.yml](../roles/template_gitops/tasks/main.yml) · [process_template.yml](../roles/template_gitops/tasks/process_template.yml) · [process_composite.yml](../roles/template_gitops/tasks/process_composite.yml)

---

## Installation

```bash
# 1. Activate your Python virtual environment
cd ~/TECOPS-2599/Support/Resources/Ansible
source ~/tecops-venv/bin/activate   # venv created by install-ansible.sh; adjust path as needed

# 2. Install Python dependencies
pip install -r requirements.txt

# 3. Install Ansible Galaxy collections
ansible-galaxy collection install -r requirements.yml

# 4. Fix directory permissions (one-time — Ansible ignores ansible.cfg in world-writable dirs)
chmod o-w .

# 5. Set up the shared vault once (see Configuration section below);
#    skip this if you already created it for another stage
cp group_vars/all/vault.yml.example group_vars/all/vault.yml
# Edit group_vars/all/vault.yml, then encrypt it:
ansible-vault encrypt group_vars/all/vault.yml
head -1 group_vars/all/vault.yml   # Expect: $ANSIBLE_VAULT;1.1;AES256
```

`ansible.cfg` reads the vault password from `~/.vault_pass`. If it does not exist yet: `echo 'YourVaultPassword' > ~/.vault_pass && chmod 600 ~/.vault_pass`.

---

## Configuration

### Inventory Variables

Connection settings live in the shared [`inventory.yml`](../inventory.yml) (host `catalyst_center`). The Git repository, project and template settings are role defaults in [`roles/template_gitops/defaults/main.yml`](../roles/template_gitops/defaults/main.yml); override any of them in `inventory.yml` or with `-e`. Nothing is hard-coded in the playbook.

#### Catalyst Center Connection

These variables authenticate to the CatC REST API via the `cisco.dnac` collection. `inventory.yml` derives every `dnac_*` value from the matching `catc_*` value (and `dnac_username` / `dnac_password` from `catc_username` / `catc_password` in the vault), so edit `catc_*`:

| Variable | Example | Description |
|---|---|---|
| `dnac_host` | `198.18.129.100` | CatC management IP or hostname (from `catc_host`) |
| `dnac_port` | `443` | HTTPS port (default: 443) (from `catc_port`) |
| `dnac_version` | `2.3.7.9` | CatC version — controls which SDK API paths are used. Set to the highest version that the SDK knows, even if your appliance is newer. (from `catc_version`) |
| `dnac_verify` | `false` | Set `true` for production (requires a trusted cert). `false` disables TLS verification for lab. (from `catc_verify`) |
| `dnac_debug` | `false` | Enables SDK debug output to `dnac.log`. Follows the shared `catc_debug: false`; stage 06 used to run with `dnac_debug: true` — use `-e catc_debug=true` for the old verbosity. |
| `dnac_log_level` | `INFO` | Log verbosity: `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `dnac_log` | `true` | Writes SDK log to `dnac.log` in the directory you run `ansible-playbook` from (`Support/Resources/Ansible`) |

#### GitHub Repository

Defaults in `roles/template_gitops/defaults/main.yml`:

| Variable | Example | Description |
|---|---|---|
| `git_repo` | `https://github.com/org/repo.git` | Full GitHub repository URL |
| `git_branch` | `main` | Branch to read templates from |
| `git_repo_subfolder` | `Projects/BGP_EVPN/DayNTemplates` | Subfolder within the repo to scan for `.j2` and `.yml` files. Leave blank to scan the entire repository root. |
| `git_api_base_url` | `https://api.github.com` | Override for GitHub Enterprise instances (commented out in the role defaults; the role falls back to `https://api.github.com`) |

> **Note on `git_token`:** This variable is intentionally absent from `inventory.yml` and the role defaults and is defined only in the shared vault, `group_vars/all/vault.yml`. See the [Vault section](#vault--encrypted-credentials) below.

#### Catalyst Center Project

Default in `roles/template_gitops/defaults/main.yml`:

| Variable | Example | Description |
|---|---|---|
| `projectName` | `Building P0` | CatC project where templates are created or updated. If not set (comment it out in the role defaults), the playbook uses the name of the folder that holds the first template (`dirname | basename` of its path). |

#### Template Defaults

These values, defined in `roles/template_gitops/defaults/main.yml`, are applied to every template created in CatC:

| Variable | Default | Description |
|---|---|---|
| `template_extension` | `j2` | File extension to treat as templates. Change to `j2` only — do not use `jinja`. |
| `include_diff_header` | `false` | When `true`, embeds the last git diff patch as `{## ... ##}` Jinja comments at the top of each template for traceability |
| `default_software_type` | `IOS` | Maps to `softwareType` in the CatC template API |
| `default_software_variant` | `XE` | Maps to `softwareVariant` — `XE`, `XR`, or `NX` |
| `default_template_version` | `1.0` | Version label written to CatC. Does not auto-increment. |
| `catc_template_summary_maxchar` | `1024` | Maximum length (characters) of the per-template commit summary (`date \| message [author]`). The summary is built but not sent to CatC, so this does not affect the template description. |
| `default_device_types` | *(list — see below)* | List of device families and series that can use these templates. Must match what CatC knows about your devices. |

#### GitOps runner settings

These are also in `roles/template_gitops/defaults/main.yml`. With the defaults, stage 06 behaves as before: it syncs every template. The [GitOps runner](../gitops/README.md), `gitops-run.sh`, sets the first two when the Cisco Workflows GitOps Dispatcher deploys a merged data-model change.

| Variable | Default | Description |
|---|---|---|
| `template_gitops_only_files` | `[]` | Sync only these template files, by name, for example `['DEFN-CLIENT-PORTS.j2']`. A composite definition (`.yml`) is synced only if it is listed too. The run fails if a listed file is not in the repository. |
| `gitops_runner_job` | `""` | Set by the runner to its job ID. Empty means a manual run. |
| `gitops_hold_labels` | `['gitops-pending', 'gitops-reschedule']` | A manual run first asks GitHub for pull requests with these labels. Such a change is merged but waits for its scheduled time, so a manual run stops: syncing now would put it live early. |
| `gitops_ignore_pending` | `false` | `true` lets a manual run go ahead even while scheduled changes are waiting. |

**`default_device_types` structure:**

```yaml
default_device_types:
  - product_family: "Switches and Hubs"
    product_series: "Cisco Catalyst 9500 Series Switches"
  - product_family: "Switches and Hubs"
    product_series: "Cisco Catalyst 9000 Series Virtual Switches"
  - product_family: "Switches and Hubs"
    product_series: "Cisco Catalyst 9300 Series Switches"
  - product_family: "Switches and Hubs"
    product_series: "Cisco Catalyst 9400 Series Switches"
```

> Both `product_family` and `product_series` must be provided for every entry — partial objects cause a CatC API validation error.

---

### Vault — Encrypted Credentials

Credentials are stored in the shared vault, `group_vars/all/vault.yml`, and **never committed in plain text**. Ansible loads `group_vars/all/vault.yml` automatically for every playbook, so the playbook does not list it. `inventory.yml` maps `catc_username` / `catc_password` to `dnac_username` / `dnac_password`.

#### Vault keys used by this stage

```yaml
catc_username: "admin"
catc_password: "your_catc_password_here"
# git_token: "your_github_pat_here"
```

> **`git_token` — important for reliability**
>
> Without a token, GitHub limits unauthenticated API requests to **60/hour per IP**. With a token, the limit is **5,000/hour**. Even for public repos, always set the token to avoid rate-limit failures during runs with many templates.
>
> For **private repos** the token is required — unauthenticated access returns 404.
>
> Generate one at [github.com/settings/tokens](https://github.com/settings/tokens):
> - Public repos → `public_repo` (read) scope
> - Private repos → `repo` scope

#### Vault operations

Run from `Support/Resources/Ansible`. `ansible.cfg` points `vault_password_file` at `~/.vault_pass`, so no password flag is needed.

```bash
# Create and encrypt (first time, once for all stages)
cp group_vars/all/vault.yml.example group_vars/all/vault.yml
# edit group_vars/all/vault.yml with your values
ansible-vault encrypt group_vars/all/vault.yml

# Edit an existing encrypted vault (stays encrypted on disk)
EDITOR=nano ansible-vault edit group_vars/all/vault.yml

# View without editing
ansible-vault view group_vars/all/vault.yml
```

---

## Repository Layout — What the Playbook Reads

The playbook scans one git repository subfolder for two file types:

| File type | Pattern | Purpose |
|---|---|---|
| Template files | `*.j2` | Jinja2 templates pushed as individual templates to CatC |
| Composite definitions | `*.yml` | YAML files that define composite template membership and order |

### Template Naming Conventions

The BGP EVPN template set uses a three-tier naming structure that directly maps to the processing order:

| Prefix | Role | CatC template type | Included in composite `.yml`? |
|---|---|---|---|
| `DEFN-*.j2` | **Data definitions** — sets Jinja2 variables (VRF names, loopback IPs, VNI ranges, etc.) | Regular | ❌ No — included via `{% include %}` inside FABRIC templates at *render* time |
| `FUNC-*.j2` | **Macro libraries** — reusable Jinja2 macros and functions | Regular | ❌ No — same as DEFN |
| `FABRIC-*.j2` | **Top-level config templates** — render actual IOS-XE configuration pushed to devices | Regular | ✅ Yes — listed as members in the composite `.yml` |

**Current template set (BGP EVPN project — 20 templates + 1 composite):**

```
# Data definitions (DEFN-*) — 9 templates
DEFN-CLIENT-PORTS.j2    Port assignment variables for client-facing interfaces
DEFN-L3OUT.j2           L3 handoff / external routing variables
DEFN-LOOPBACKS.j2       Loopback IP address variables
DEFN-MCAST.j2           Multicast underlay variables (RP, groups)
DEFN-NAC.j2             ISE / NAC policy variables
DEFN-OVERLAY.j2         VXLAN overlay VNI and VLAN mapping variables
DEFN-ROLES.j2           Device role assignments (Spine / Leaf / Border)
DEFN-VNIOFFSETS.j2      Per-VRF VNI offset variables
DEFN-VRF.j2             VRF name and route-target variables

# Macro libraries (FUNC-*) — 2 templates
FUNC-CLIENT-PORTS.j2    Macros for client port configuration rendering
FUNC-VRF-LOOKUP.j2      Macros for VRF lookup and RT/RD construction

# Configuration templates (FABRIC-*) — 9 templates
FABRIC-CLIENT-PORTS.j2  Access/trunk port configuration for client-facing interfaces
FABRIC-EVPN.j2          BGP EVPN address-family configuration
FABRIC-L3OUT.j2         L3 external handoff configuration
FABRIC-LOOPBACKS.j2     Loopback interface configuration
FABRIC-MCAST.j2         PIM sparse-mode and RP configuration
FABRIC-NAC.j2           ISE / 802.1X policy configuration
FABRIC-NVE.j2           NVE (network virtualization endpoint) configuration
FABRIC-OVERLAY.j2       VLAN and VNI-to-VRF mapping configuration
FABRIC-VRF.j2           VRF definition and BGP peering configuration

# Composite template (*.yml → *.j2) — 1 template
BGP-EVPN-BUILD.j2       Ordered wrapper: applies all 9 FABRIC-* templates in sequence
```

### Composite Definition Files (.yml)

A `.yml` file placed anywhere inside `git_repo_subfolder` defines one composite template in CatC. It contains nothing more than an ordered list of member template names:

```yaml
# BGP-EVPN-BUILD.yml
# ─────────────────────────────────────────────────────
# Defines the ordered list of templates in this composite.
# The list order controls the sequence in which templates
# are rendered and pushed to the device.
#
# IMPORTANT:
#   - Only list FABRIC-* top-level templates here.
#   - DEFN-* and FUNC-* are included inside the FABRIC
#     templates via Jinja {% include %} — do NOT add them.
# ─────────────────────────────────────────────────────

# Optional: override the composite name in CatC.
# Defaults to filename with .yml → .j2 (BGP-EVPN-BUILD.j2)
# composite_name: "CUSTOM-NAME.j2"

templates:
  - name: "FABRIC-VRF.j2"          # 1. VRF definitions first (BGP peering depends on VRFs)
  - name: "FABRIC-LOOPBACKS.j2"    # 2. Loopback interfaces (VTEP source for NVE)
  - name: "FABRIC-L3OUT.j2"        # 3. L3 external handoffs
  - name: "FABRIC-NVE.j2"          # 4. VXLAN NVE interface (VTEP)
  - name: "FABRIC-MCAST.j2"        # 5. Underlay multicast (RP, PIM)
  - name: "FABRIC-EVPN.j2"         # 6. BGP EVPN address-family
  - name: "FABRIC-OVERLAY.j2"      # 7. VLAN to VNI mapping
  - name: "FABRIC-CLIENT-PORTS.j2" # 8. Client-facing port configuration
  - name: "FABRIC-NAC.j2"          # 9. 802.1X / ISE policy
```

This file produces the composite template `BGP-EVPN-BUILD.j2` in Catalyst Center.

### Cross-Template Includes

The FABRIC-* templates reference DEFN-* and FUNC-* templates using a project-name path prefix. The playbook substitutes the actual project name at build time:

```jinja2
{# At the top of FABRIC-VRF.j2 #}
{% include "{{ TEMPLATE_PROJECT_NAME }}/DEFN-VRF.j2" %}
{% include "{{ TEMPLATE_PROJECT_NAME }}/FUNC-VRF-LOOKUP.j2" %}
```

`{{ TEMPLATE_PROJECT_NAME }}` is replaced by the value of `projectName` from the role defaults (e.g., `Building P0`) before the template is uploaded to CatC. This is why DEFN-* and FUNC-* templates must exist in CatC *before* the FABRIC-* templates that include them can be rendered correctly.

---

## How It Works

The playbook runs in five sequential stages. All five happen within a single Ansible play targeting the `catalyst_center` inventory host.

### Logical Flow Diagram

![Logical Flow](diagrams/06-template-gitops-logical-flow.png)

> Source: [`diagrams/06-template-gitops-logical-flow.drawio`](diagrams/06-template-gitops-logical-flow.drawio). Edit it in draw.io, then re-export the PNG from `docs/`: `drawio --export --format png --scale 2 --border 0 --output diagrams/06-template-gitops-logical-flow.png diagrams/06-template-gitops-logical-flow.drawio`

---

### Stage 1 — Pre-flight Checks & Fetch Repository Tree

Before fetching any templates, the playbook validates that the repository and branch are accessible. This avoids wasting time on authentication failures or typos in `git_repo` / `git_branch`.

**URL parsing:**

```
git_repo: "https://github.com/imanassypov/TECOPS-2599.git"
                │
                ▼  regex_replace (strip https://github.com/ and .git)
git_repo_slug = "imanassypov/TECOPS-2599"
```

**Scheduled-change check (manual runs only):** the [GitOps Pipeline](../../README.md#gitops-pipeline) merges a scheduled change into `main` before its time, and labels its pull request `gitops-pending`. A manual run would sync it early, so it first asks GitHub for pull requests with each label in `gitops_hold_labels` and stops if there are any. Runs started by [`gitops-run.sh`](../gitops/README.md) set `gitops_runner_job` and skip this check, as does `-e gitops_ignore_pending=true`.

```
GET https://api.github.com/repos/{git_repo_slug}/issues?state=all&per_page=100&labels=gitops-pending
GET https://api.github.com/repos/{git_repo_slug}/issues?state=all&per_page=100&labels=gitops-reschedule
    ← [] for both: go on
    ← any pull request: fail — "Pull requests #12 are merged but wait for their scheduled time ..."
```

**Pre-flight API calls:**

```
GET https://api.github.com/repos/{git_repo_slug}
    ← 200 OK: repo accessible
    ← 404: fail — "Repository not found: '{git_repo_slug}'. Verify git_repo in inventory (HTTP 404)."
    ← any other status (for example 403 rate limit): the uri task itself fails

GET https://api.github.com/repos/{git_repo_slug}/branches/{git_branch}
    ← 200 OK: branch exists
    ← 404: fail — "Branch '{git_branch}' not found in '{git_repo_slug}'. Verify git_branch in inventory (HTTP 404)."
```

**Fetch recursive file tree:**

```
GET https://api.github.com/repos/{git_repo_slug}/git/trees/{git_branch}?recursive=1
    Headers:
      Accept: application/vnd.github+json
      X-GitHub-Api-Version: 2022-11-28
      Authorization: Bearer {git_token}   ← only if git_token defined

    ← {
        "tree": [
          {"type": "blob", "path": "Projects/BGP_EVPN/DayNTemplates/DEFN-VRF.j2",          "sha": "..."},
          {"type": "blob", "path": "Projects/BGP_EVPN/DayNTemplates/FABRIC-VRF.j2",         "sha": "..."},
          {"type": "blob", "path": "Projects/BGP_EVPN/DayNTemplates/BGP-EVPN-BUILD.yml",    "sha": "..."},
          ...
        ]
      }
```

**File filtering (applied to `tree[]`):**

```
git_repo_subfolder = "Projects/BGP_EVPN/DayNTemplates"
git_tree_prefix    = "Projects/BGP_EVPN/DayNTemplates/"

All tree entries where:
  type == "blob"
  AND path starts with "Projects/BGP_EVPN/DayNTemplates/"
  AND path ends with ".j2"   → api_template_files[]   (20 files)

All tree entries where:
  type == "blob"
  AND path starts with "Projects/BGP_EVPN/DayNTemplates/"
  AND path ends with ".yml"  → api_composite_files[]  (1 file)
```

**GitOps file filter (only when `template_gitops_only_files` is set):** both lists keep only the files whose name is listed, for example `['DEFN-CLIENT-PORTS.j2']`. The run fails if a listed file is not found. `gitops-run.sh` sets this list to the DEFN files of the change it deploys.

---

### Stage 2 — Fetch File Contents & Commit Metadata

For each file identified in Stage 1, the playbook fetches the content and — for templates — the latest commit metadata.

**For each `.j2` template:**

```
# 1. Fetch raw template content
GET https://raw.githubusercontent.com/{slug}/{branch}/{path}
    ← raw Jinja2 text (e.g., the full FABRIC-VRF.j2 configuration template)

# 2. Fetch last commit metadata
GET https://api.github.com/repos/{slug}/commits
    ?path={path}&per_page=1&sha={branch}
    ← [
        {
          "sha": "abc123...",
          "commit": {
            "author": {
              "name": "Igor Manassypov",
              "date": "2026-03-15T14:22:10Z"
            },
            "message": "Add FABRIC-CLIENT-PORTS template"
          }
        }
      ]

# 3. (Optional — when include_diff_header: true)
GET https://api.github.com/repos/{slug}/commits/{sha}
    ← {
        "files": [
          {
            "filename": "Projects/BGP_EVPN/DayNTemplates/FABRIC-CLIENT-PORTS.j2",
            "patch": "@@ -0,0 +1,42 @@\n+{# Client port configuration ... #}"
          }
        ]
      }
```

**For each `.yml` composite definition:**

```
GET https://raw.githubusercontent.com/{slug}/{branch}/{path}
    ← raw YAML text content of BGP-EVPN-BUILD.yml
```

**Result — enriched objects assembled:**

```yaml
# enriched_template_files[] — one entry per .j2 file
- name: "FABRIC-VRF.j2"
  path: "Projects/BGP_EVPN/DayNTemplates/FABRIC-VRF.j2"
  content: "{% include \"{{ TEMPLATE_PROJECT_NAME }}/DEFN-VRF.j2\" %}\n..."
  commit_message: "2026-03-15T14:22:10Z | Add FABRIC-CLIENT-PORTS template [Igor Manassypov]"
  diff_content: "@@ -10,5 +10,6 @@..."   # empty string if include_diff_header: false

# enriched_composite_files[] — one entry per .yml file
- name: "BGP-EVPN-BUILD.yml"
  path: "Projects/BGP_EVPN/DayNTemplates/BGP-EVPN-BUILD.yml"
  content: "templates:\n  - name: \"FABRIC-VRF.j2\"\n  ..."
```

> **`catc_template_summary_maxchar`** — the `commit_message` field is truncated to this length (default 1024 characters). The format is `<date> | <message> [<author>]`, or `Synced from Git` when the file has no commit. `process_template.yml` copies `commit_message` but does not send it to CatC: the template description is the fixed text `Template synced from Git <git_repo> repository, branch <git_branch>`.

---

### Stage 3 — Dynamic Template Ordering

This is the key intelligence of the playbook. Rather than maintaining a static list of template names in a specific order, the playbook **derives the processing order automatically** from the composite definition files.

**Why order matters:**

| Order | Why required |
|---|---|
| DEFN-* and FUNC-* processed first | FABRIC-* templates use `{% include "Project/DEFN-VRF.j2" %}` — the referenced template must exist in CatC before CatC can validate the FABRIC template |
| FABRIC-* processed second | The composite template's `containing_templates` references FABRIC-* templates by name — they must exist in CatC before the composite can be created |
| Composite processed last | Has a hard dependency on all its member FABRIC-* templates already existing in CatC |

**How the ordering is determined:**

```
Step 1: Parse each enriched_composite_files[].content as YAML
        → extract the list of template names under "templates:"

        composite_referenced_templates = [
          "FABRIC-VRF.j2",
          "FABRIC-LOOPBACKS.j2",
          "FABRIC-L3OUT.j2",
          "FABRIC-NVE.j2",
          "FABRIC-MCAST.j2",
          "FABRIC-EVPN.j2",
          "FABRIC-OVERLAY.j2",
          "FABRIC-CLIENT-PORTS.j2",
          "FABRIC-NAC.j2"
        ]

Step 2: For each template in enriched_template_files[]:

  template.name IN composite_referenced_templates?
  ├── YES → priority_template_list[]   (FABRIC-* templates)
  └── NO  → regular_template_list[]   (DEFN-* and FUNC-* templates)

Step 3: sorted_template_files = regular_template_list + priority_template_list

        Processing order:
          1. DEFN-CLIENT-PORTS.j2       ← regular (not in composite)
          2. DEFN-L3OUT.j2              ← regular
          3. DEFN-LOOPBACKS.j2          ← regular
          4. DEFN-MCAST.j2              ← regular
          5. DEFN-NAC.j2                ← regular
          6. DEFN-OVERLAY.j2            ← regular
          7. DEFN-ROLES.j2              ← regular
          8. DEFN-VNIOFFSETS.j2         ← regular
          9. DEFN-VRF.j2                ← regular
         10. FUNC-CLIENT-PORTS.j2       ← regular
         11. FUNC-VRF-LOOKUP.j2         ← regular
         12. FABRIC-CLIENT-PORTS.j2     ← priority (in composite)
         13. FABRIC-EVPN.j2             ← priority
         14. FABRIC-L3OUT.j2            ← priority
         15. FABRIC-LOOPBACKS.j2        ← priority
         16. FABRIC-MCAST.j2            ← priority
         17. FABRIC-NAC.j2              ← priority
         18. FABRIC-NVE.j2              ← priority
         19. FABRIC-OVERLAY.j2          ← priority
         20. FABRIC-VRF.j2              ← priority

Step 4: Composites are processed separately (after all 20 regular templates)
          21. BGP-EVPN-BUILD.j2         ← composite
```

Adding or removing templates from the repository automatically adjusts the ordering — no playbook changes required.

---

### Stage 4 — Build Workflow Configurations

The playbook loops over the sorted template list and composite list, calling an included role task file (`roles/template_gitops/tasks/`) for each item. Each task file appends one configuration entry to a running list:

```
sorted_template_files[] (20 entries)
  └── include_tasks: process_template.yml  (runs 20 times)
        └── appends one entry to template_workflow_configs[]

enriched_composite_files[] (1 entry)
  └── include_tasks: process_composite.yml (runs 1 time)
        └── appends one entry to composite_workflow_configs[]
```

See the [Task File Reference](#task-file-reference) section for exact payload structures.

---

### Stage 5 — Sync to Catalyst Center

Two sequential calls to `cisco.dnac.template_workflow_manager` with `state: merged`:

```
Call 1 — Regular templates (all 20)
─────────────────────────────────────
cisco.dnac.template_workflow_manager:
  state: merged
  config: "{{ template_workflow_configs }}"   ← list of 20 entries

  For each template in the list:
    Does it exist in CatC project?
    ├── No  → CREATE template (POST to /template-programmer/project/{id}/template)
    └── Yes → UPDATE template (PUT with new content + new version)

Call 2 — Composite template (1 entry, after Call 1 completes; skipped when no .yml composites were found)
──────────────────────────────────────────────────────────────
cisco.dnac.template_workflow_manager:
  state: merged
  config: "{{ composite_workflow_configs }}"  ← list of 1 entry

  Does it exist in CatC project?
  ├── No  → CREATE composite (all member templates from Call 1 now guaranteed to exist)
  └── Yes → UPDATE composite (member list re-synced)
```

Both calls are **idempotent**: if a template already exists in CatC with identical content, the module performs no action on it (Ansible shows `ok` instead of `changed`).

---

## Task File Reference

### process_template.yml

File: [`roles/template_gitops/tasks/process_template.yml`](../roles/template_gitops/tasks/process_template.yml)

Called once per template in the `sorted_template_files` loop. Receives the `template_file` loop variable.

**Input — `template_file` object:**

```yaml
name: "FABRIC-VRF.j2"
path: "Projects/BGP_EVPN/DayNTemplates/FABRIC-VRF.j2"
content: "{% include \"{{ TEMPLATE_PROJECT_NAME }}/DEFN-VRF.j2\" %}\n..."
commit_message: "2026-03-15T14:22:10Z | Add FABRIC-CLIENT-PORTS template [Igor Manassypov]"
diff_content: ""   # empty when include_diff_header: false
```

**Processing steps:**

```
Step 1 — Resolve project name placeholder
  Replace every occurrence of {{ TEMPLATE_PROJECT_NAME }} in template content
  with the value of projectName from the role defaults (e.g., "Building P0")

  Before: {% include "{{ TEMPLATE_PROJECT_NAME }}/DEFN-VRF.j2" %}
  After:  {% include "Building P0/DEFN-VRF.j2" %}

Step 2 — Wrap diff (if include_diff_header: true)
  Each line of diff_content is wrapped in a Jinja2 comment:
  "@@ -10,5 +10,6 @@" → "{## @@ -10,5 +10,6 @@ ##}"
  The full wrapped diff becomes diff_content_raw.

Step 3 — Assemble final template content
  template_content = diff_content_raw + template_content_raw
  (diff header at top, Jinja2 configuration content below)

Step 4 — Build the config entry
  Append to template_workflow_configs[]
  (template_description is fixed text; commit_message from Step 1 is not used)
```

**Output — one entry appended to `template_workflow_configs[]`:**

```yaml
configuration_templates:
  template_name: "FABRIC-VRF.j2"
  project_name: "Building P0"
  language: "JINJA"
  template_content: |
    {% include "Building P0/DEFN-VRF.j2" %}
    {% include "Building P0/FUNC-VRF-LOOKUP.j2" %}
    ...
  template_description: "Template synced from Git https://github.com/imanassypov/TECOPS-2599.git repository, branch main"
  device_types:
    - product_family: "Switches and Hubs"
      product_series: "Cisco Catalyst 9500 Series Switches"
    - product_family: "Switches and Hubs"
      product_series: "Cisco Catalyst 9000 Series Virtual Switches"
    - product_family: "Switches and Hubs"
      product_series: "Cisco Catalyst 9300 Series Switches"
    - product_family: "Switches and Hubs"
      product_series: "Cisco Catalyst 9400 Series Switches"
  software_type: "IOS"
  software_variant: "XE"
  software_version: null
  template_params: []
  failure_policy: "ABORT_TARGET_ON_ERROR"
  version: "1.0"
  tags: []
```

---

### process_composite.yml

File: [`roles/template_gitops/tasks/process_composite.yml`](../roles/template_gitops/tasks/process_composite.yml)

Called once per composite definition file. Receives the `composite_file` loop variable.

**Input — `composite_file` object:**

```yaml
name: "BGP-EVPN-BUILD.yml"
path: "Projects/BGP_EVPN/DayNTemplates/BGP-EVPN-BUILD.yml"
content: |
  templates:
    - name: "FABRIC-VRF.j2"
    - name: "FABRIC-LOOPBACKS.j2"
    ...
```

**Processing steps:**

```
Step 1 — Parse YAML content
  composite_def = content | from_yaml
  → {
      templates: [
        {name: "FABRIC-VRF.j2"},
        {name: "FABRIC-LOOPBACKS.j2"},
        ...
      ]
    }

Step 2 — Resolve composite name
  composite_name = composite_def.composite_name
                ?? filename with .yml replaced by .j2
                = "BGP-EVPN-BUILD.j2"

Step 3 — Build containing_templates_list[]
  For each template name in composite_def.templates, create an entry:
  {
    name:             "FABRIC-VRF.j2"
    composite:        false
    project_name:     "Building P0"
    language:         "JINJA"
    description:      "description"
    device_types:     [...]
    software_type:    "IOS"
    software_variant: "XE"
    templateParams:   []
    tags:             []
  }

Step 4 — Build the composite config entry
  Append to composite_workflow_configs[]

Step 5 — Reset containing_templates_list = []
  (required — prevents member list from accumulating across composites)
```

**Output — one entry appended to `composite_workflow_configs[]`:**

```yaml
configuration_templates:
  template_name: "BGP-EVPN-BUILD.j2"
  project_name: "Building P0"
  composite: true
  language: "JINJA"
  template_content: ""           # always empty — rendered content comes from members
  template_description: "Composite template synced from Git repository"
  device_types:
    - product_family: "Switches and Hubs"
      product_series: "Cisco Catalyst 9500 Series Switches"
    - product_family: "Switches and Hubs"
      product_series: "Cisco Catalyst 9000 Series Virtual Switches"
    - product_family: "Switches and Hubs"
      product_series: "Cisco Catalyst 9300 Series Switches"
    - product_family: "Switches and Hubs"
      product_series: "Cisco Catalyst 9400 Series Switches"
  software_type: "IOS"
  software_variant: "XE"
  software_version: null
  template_params: []
  failure_policy: "ABORT_TARGET_ON_ERROR"
  version: "1.0"
  containing_templates:
    - name: "FABRIC-VRF.j2"
      composite: false
      project_name: "Building P0"
      language: "JINJA"
      description: "description"
      device_types: [...]
      software_type: "IOS"
      software_variant: "XE"
      templateParams: []
      tags: []
    - name: "FABRIC-LOOPBACKS.j2"
      # ... same structure ...
    # ... 7 more FABRIC-* entries ...
  tags: []
```

---

## API Payload Reference

### GitHub API — Repository Tree

```http
GET https://api.github.com/repos/{owner}/{repo}/git/trees/{branch}?recursive=1
Accept: application/vnd.github+json
X-GitHub-Api-Version: 2022-11-28
Authorization: Bearer ghp_...   (if git_token defined)
```

Response (abbreviated):
```json
{
  "sha": "abc123...",
  "tree": [
    {"path": "Projects/BGP_EVPN/DayNTemplates/DEFN-VRF.j2",         "type": "blob", "sha": "..."},
    {"path": "Projects/BGP_EVPN/DayNTemplates/FABRIC-VRF.j2",        "type": "blob", "sha": "..."},
    {"path": "Projects/BGP_EVPN/DayNTemplates/BGP-EVPN-BUILD.yml",   "type": "blob", "sha": "..."}
  ],
  "truncated": false
}
```

> If `truncated: true`, the repository has more than 100,000 files. This playbook does not check `truncated` and does not page through the tree. `git_repo_subfolder` cannot work around this: the request always lists the whole branch, and the subfolder filter runs on the returned list.

### GitHub API — Last Commit per File

```http
GET https://api.github.com/repos/{owner}/{repo}/commits
    ?path=Projects/BGP_EVPN/DayNTemplates/FABRIC-VRF.j2&per_page=1&sha=main
```

Response (abbreviated):
```json
[
  {
    "sha": "def456...",
    "commit": {
      "author": {
        "name": "Igor Manassypov",
        "date": "2026-03-15T14:22:10Z"
      },
      "message": "feat: add client-ports template"
    }
  }
]
```

### CatC — template_workflow_manager (state: merged)

The `cisco.dnac.template_workflow_manager` module translates each `configuration_templates` entry into the appropriate CatC Template Programmer API calls. The `state: merged` behaviour:

- Template does **not** exist in project → `POST /dna/intent/api/v1/template-programmer/project/{projectId}/template`
- Template **exists** and content has changed → `PUT /dna/intent/api/v1/template-programmer/template/{templateId}` + `POST .../template/version` (commit)
- Template exists and content is identical → no-op (`ok` in Ansible output)

---

## Running the Playbook

All commands assume you are in the Ansible root with the virtual environment activated. `ansible.cfg` supplies the inventory and the vault password file (`~/.vault_pass`).

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible

# Standard run — reads inventory.yml automatically via ansible.cfg
ansible-playbook playbooks/06_sync_templates.yml

# Override specific role defaults at runtime
ansible-playbook playbooks/06_sync_templates.yml \
  -e "projectName=MyTestProject" \
  -e "git_branch=feature-xyz"

# Verbose SDK output (stage 06 used to run with dnac_debug: true)
ansible-playbook playbooks/06_sync_templates.yml -e catc_debug=true

# Syntax check (no connection required)
ansible-playbook playbooks/06_sync_templates.yml --syntax-check

# --check is not a dry run for this stage: ansible.builtin.uri and template_workflow_manager
# do not support check mode, so their tasks are skipped and the play stops at
# "Fail if GitHub repository not found" (there is no HTTP status to test).
```

---

## Debug Mode

Stage 06 has no debug tasks. To trace the `template_workflow_manager` SDK calls, add `-e catc_debug=true`:

```bash
ansible-playbook playbooks/06_sync_templates.yml -e catc_debug=true
```

The GitHub API calls use `ansible.builtin.uri`, which the SDK tracing does not cover.

---

## Expected Output

A successful run with 20 regular templates and 1 composite (all already up to date):

```
PLAY [Template Synchronization from Git using Template Workflow Manager] ******

TASK [Gathering Facts] ********************************************************
ok: [catalyst_center]

TASK [template_gitops : Set execution timestamp] ******************************
ok: [catalyst_center]

TASK [template_gitops : Parse GitHub repository slug from git_repo URL] ******
ok: [catalyst_center]

TASK [template_gitops : Build GitHub auth header] *****************************
ok: [catalyst_center]

TASK [template_gitops : Verify GitHub repository is accessible] **************
ok: [catalyst_center]

TASK [template_gitops : Fail if GitHub repository not found] *****************
skipping: [catalyst_center]

TASK [template_gitops : Verify Git branch exists in repository] **************
ok: [catalyst_center]

TASK [template_gitops : Fail if Git branch not found in repository] **********
skipping: [catalyst_center]

TASK [template_gitops : Fetch repository file tree from GitHub API] **********
ok: [catalyst_center]

TASK [template_gitops : Build subfolder prefix filter] ***********************
ok: [catalyst_center]

TASK [template_gitops : Build template and composite file lists from repository tree] ***
ok: [catalyst_center]

TASK [template_gitops : Get Project name from template folder] ***************
ok: [catalyst_center]

TASK [template_gitops : Fetch template file contents from GitHub] ************
ok: [catalyst_center] => (item=DEFN-CLIENT-PORTS.j2)
ok: [catalyst_center] => (item=DEFN-L3OUT.j2)
...
ok: [catalyst_center] => (item=FUNC-VRF-LOOKUP.j2)

TASK [template_gitops : Fetch last commit info for each template file] *******
ok: [catalyst_center] => (item=DEFN-CLIENT-PORTS.j2)
...

TASK [template_gitops : Fetch commit diff for each template file] ************
skipping: [catalyst_center] => (item=DEFN-CLIENT-PORTS.j2)
...
skipping: [catalyst_center]    ← include_diff_header: false

TASK [template_gitops : Build enriched template file objects] ****************
ok: [catalyst_center] => (item=DEFN-CLIENT-PORTS.j2)
...

TASK [template_gitops : Fetch composite definition file contents from GitHub] ***
ok: [catalyst_center] => (item=BGP-EVPN-BUILD.yml)

TASK [template_gitops : Build enriched composite file objects] ***************
ok: [catalyst_center] => (item=BGP-EVPN-BUILD.yml)

TASK [template_gitops : Extract templates referenced in composite definitions] ***
ok: [catalyst_center] => (item=BGP-EVPN-BUILD.yml)

TASK [template_gitops : Separate templates into priority and regular lists] ***
ok: [catalyst_center]

TASK [template_gitops : Build template lists based on composite references] ***
ok: [catalyst_center] => (item={'name': 'DEFN-CLIENT-PORTS.j2', ...})
...

TASK [template_gitops : Set template processing order (regular first for dependencies, then priority)] ***
ok: [catalyst_center]

TASK [template_gitops : Process regular templates in correct order] **********
included: .../roles/template_gitops/tasks/process_template.yml for catalyst_center => (item={'name': 'DEFN-CLIENT-PORTS.j2', ...})
...

TASK [template_gitops : Extract template metadata for DEFN-CLIENT-PORTS.j2] ***
ok: [catalyst_center]

TASK [template_gitops : Assemble final template content for DEFN-CLIENT-PORTS.j2] ***
ok: [catalyst_center]

TASK [template_gitops : Build template workflow configuration for DEFN-CLIENT-PORTS.j2] ***
ok: [catalyst_center]
...    ← the same three tasks for each of the 20 templates

TASK [template_gitops : Process composite templates] *************************
included: .../roles/template_gitops/tasks/process_composite.yml for catalyst_center => (item={'name': 'BGP-EVPN-BUILD.yml', ...})

TASK [template_gitops : Load composite definition from BGP-EVPN-BUILD.yml] ***
ok: [catalyst_center]

TASK [template_gitops : Extract composite metadata] **************************
ok: [catalyst_center]

TASK [template_gitops : Build containing templates list] *********************
ok: [catalyst_center] => (item=FABRIC-VRF.j2)
...
ok: [catalyst_center] => (item=FABRIC-NAC.j2)

TASK [template_gitops : Build composite workflow configuration for BGP-EVPN-BUILD.j2] ***
ok: [catalyst_center]

TASK [template_gitops : Reset containing templates list] *********************
ok: [catalyst_center]

TASK [template_gitops : Synchronize all templates using template_workflow_manager] ***
ok: [catalyst_center]    ← "ok" means templates already exist with matching content

TASK [template_gitops : Synchronize composite templates using template_workflow_manager] ***
ok: [catalyst_center]

TASK [template_gitops : Display synchronization summary] *********************
ok: [catalyst_center] =>
  msg:
    - "Template synchronization completed successfully"
    - "Project: Building P0"
    - "Regular templates synced: 20"
    - "Composite templates synced: 1"
    - "Timestamp: 2026-03-26 13:21:01"

PLAY RECAP ****************************
catalyst_center : ok=108  changed=0  unreachable=0  failed=0  skipped=3  rescued=0  ignored=0
```

> **`ok` vs `changed`:**  
> - `ok` — CatC already has the template with matching content; no changes made.  
> - `changed` — Template was created or updated.  
> - The high `ok` count (108) is normal: each of the 20 templates adds one `included:` result and three `process_template.yml` tasks (80), the composite adds one `included:` result and five `process_composite.yml` tasks (6), and fact gathering plus the other `tasks/main.yml` tasks add 22. The three skipped tasks are the two `Fail if ...` checks and the diff fetch.

---

## Playbook Ordering Dependency

This playbook is **stage 06** in the full lab automation chain. Templates must exist in CatC before a network profile (stage 07) can bind them to a site, and network profiles must exist before devices can be provisioned (stage 08).

```
01 Site Hierarchy
02 Settings
03 Credentials
04 Device Discovery
05 Assign to Site
06 Templates (this playbook) ←── syncs Jinja2 templates from GitHub to CatC
07 Network Profile            ←── binds templates to site hierarchy
08 Provision Devices          ←── provisions devices to their site
09 Composite Deployment       ←── deploys composite template to managed devices
```

[`playbooks/00_site_deploy.yml`](../playbooks/00_site_deploy.yml) runs stages 01–09 in this order.

> Running playbooks out of order will result in errors. For example, running 09 before 06 will fail because the composite `BGP-EVPN-BUILD.j2` does not yet exist in CatC.

---

## Data Transformation Reference

```
git_repo (GitHub URL)
    │
    ▼ Stage 1 — GET /repos/{slug}/git/trees/{branch}?recursive=1
raw tree[] (all files in repo)
    filter: path starts with git_repo_subfolder/
    ├─ filter: ends with .j2  → api_template_files[]
    └─ filter: ends with .yml → api_composite_files[]
    │
    ▼ Stage 2 — per template: GET raw content + GET last commit (+ diff if include_diff_header)
    │           per composite: GET raw content
enriched_template_files[]  = [{ name, path, content, commit_message, diff_content }]
enriched_composite_files[] = [{ name, path, content (raw YAML text) }]
    │
    ▼ Stage 3 — composite .yml parsed → composite_referenced_templates[]
    template NOT in composite_referenced → regular_template_list[]   ← DEFN-*, FUNC-*
    template     in composite_referenced → priority_template_list[]  ← FABRIC-*
sorted_template_files = regular_template_list + priority_template_list
    │                ← un-referenced templates first, composite members last
    ▼ Stage 4 — include_tasks: process_template.yml / process_composite.yml
template_workflow_configs[]  ← one entry per .j2 file
composite_workflow_configs[] ← one entry per .yml composite file
    │
    ▼ Stage 5 — cisco.dnac.template_workflow_manager (state: merged)
    call 1: templates  → POST /dna/intent/api/v1/template-programmer/project/{id}/template
    call 2: composites → POST /dna/intent/api/v1/template-programmer/project/{id}/template
                         (composite: true, containing_templates: [...])
```

**Before — GitHub tree API response (truncated):**

```json
{
  "tree": [
    { "path": "Projects/BGP_EVPN/DayNTemplates/DEFN-LOOPBACKS.j2",  "type": "blob" },
    { "path": "Projects/BGP_EVPN/DayNTemplates/FABRIC-NVE.j2",      "type": "blob" },
    { "path": "Projects/BGP_EVPN/DayNTemplates/BGP-EVPN-BUILD.yml",  "type": "blob" },
    { "path": "Projects/BGP_EVPN/DayNTemplates/README.md",           "type": "blob" }
  ]
}
```

> Only entries under `git_repo_subfolder/` matching `.j2` or `.yml` are kept. All other file types (`.md`, `.png`, `.json`, etc.) are silently ignored.

**After — filtered file lists:**

```json
{
  "api_template_files":  ["Projects/BGP_EVPN/DayNTemplates/DEFN-LOOPBACKS.j2", "Projects/BGP_EVPN/DayNTemplates/FABRIC-NVE.j2"],
  "api_composite_files": ["Projects/BGP_EVPN/DayNTemplates/BGP-EVPN-BUILD.yml"]
}
```

**After — template ordering decision (Stage 3):**

```
BGP-EVPN-BUILD.yml lists templates: [FABRIC-NVE.j2, ...]

regular_template_list  → [DEFN-LOOPBACKS.j2]   ← not referenced by any composite
priority_template_list → [FABRIC-NVE.j2]        ← referenced in BGP-EVPN-BUILD.yml

sorted_template_files  = [DEFN-LOOPBACKS.j2, FABRIC-NVE.j2]
```

**After — `template_workflow_configs[0]`** (submitted in Stage 5 call 1):

```json
{
  "configuration_templates": {
    "template_name":        "DEFN-LOOPBACKS.j2",
    "project_name":         "Building P0",
    "language":             "JINJA",
    "template_content":     "...",
    "template_description": "Template synced from Git https://github.com/imanassypov/TECOPS-2599.git repository, branch main",
    "device_types":         [{ "product_family": "Switches and Hubs", "product_series": "Cisco Catalyst 9500 Series Switches" }, ...],
    "software_type":        "IOS",
    "software_variant":     "XE",
    "failure_policy":       "ABORT_TARGET_ON_ERROR",
    "version":              "1.0"
  }
}
```

**After — `composite_workflow_configs[0]`** (submitted in Stage 5 call 2):

```json
{
  "configuration_templates": {
    "template_name":        "BGP-EVPN-BUILD.j2",
    "project_name":         "Building P0",
    "language":             "JINJA",
    "composite":            true,
    "template_content":     "",
    "containing_templates": [
      { "name": "FABRIC-NVE.j2",     "composite": false, "project_name": "Building P0" }
    ]
  }
}
```

Templates are synced in two separate `template_workflow_manager` calls: all individual templates first, then all composite templates. This guarantees every member template exists in Catalyst Center before the composite that references it is created or updated.

---

## Troubleshooting

| Symptom | Likely Cause | Resolution |
|---|---|---|
| `No inventory was parsed` | `ansible.cfg` is being ignored | Run `chmod o-w .` in `Support/Resources/Ansible` — Ansible ignores `ansible.cfg` in world-writable directories |
| `Repository not found` (404 from GitHub) | `git_repo` URL incorrect, or repo is private without a token | Verify `git_repo` in `roles/template_gitops/defaults/main.yml` (or your override in `inventory.yml` / `-e`); set `git_token` in `group_vars/all/vault.yml` for private repos |
| `Branch not found` (404 from GitHub) | `git_branch` does not exist in the repository | Verify `git_branch` in `roles/template_gitops/defaults/main.yml` (or your override in `inventory.yml` / `-e`) |
| `HTTP Error 403: rate limit exceeded` | No `git_token` set; GitHub limits unauthenticated calls to 60/hr per IP | Set `git_token` in `group_vars/all/vault.yml` — authenticated calls allow 5,000/hr |
| `NCTP10073: syntax error in template` | CatC Jinja2 parser limitation — some Python Jinja2 syntax is not supported (e.g., `not X in Y` vs `X not in Y`) | Rewrite the affected line in the source template; `not in` may need to be written as `not X in Y` |
| Composite created but device config is wrong | Member templates applied in wrong order | Check the `templates:` list order in your `.yml` composite definition — the order maps directly to the device config rendering sequence |
| Template update not reflected in CatC | Template content appears identical to CatC | `template_workflow_manager` compares content — ensure the file actually changed in Git before running the sync |
| `VAULT_CiPHER_SUITE unavailable` | Python `cryptography` package not installed | Run `pip install -r requirements.txt` |
| Missing templates after partial run | Playbook was interrupted mid-run (process killed, connection lost) | Re-run the playbook — `state: merged` is idempotent; completed templates are skipped, missing ones are created |
| Wrong templates synced (wrong project or subfolder) | `projectName` or `git_repo_subfolder` misconfigured | Verify both in `roles/template_gitops/defaults/main.yml` (or your overrides); the synchronization summary shows `Project`, and the `Fetch template file contents from GitHub` loop lists each template file |
