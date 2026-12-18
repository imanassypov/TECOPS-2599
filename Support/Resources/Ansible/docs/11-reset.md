# 11 — Cisco Catalyst Center: Reset

> **Playbook:** [`playbooks/11_reset.yml`](../playbooks/11_reset.yml)  
> **Role:** [`roles/catc_cleanup/`](../roles/catc_cleanup/README.md) (reuses `roles/site_hierarchy/tasks/delete_site.yml` for site deletion)  
> **Shared role:** [`roles/catc_common/`](../roles/catc_common/) — loads and validates `settings.json`  
> **Modules:** `cisco.catalystcenter.areas/buildings/floors`, `cisco.dnac.inventory_workflow_manager`, `cisco.dnac.global_credential_delete`, `ansible.builtin.uri`  
> **Minimum CatC:** 2.3.7.9 | **Collections:** `cisco.catalystcenter 2.1.3`, `cisco.dnac 6.46.0`  
> **Authors:** Igor Manassypov — Systems Engineer (imanassy@cisco.com)  
> **Copyright © 2024–2026 Cisco Systems, Inc. All rights reserved.**

---

## Table of Contents

1. [Overview](#overview)
2. [Reset Order](#reset-order)
3. [Scoping — What Is Never Deleted](#scoping--what-is-never-deleted)
4. [Running the Playbook](#running-the-playbook)
5. [Options](#options)
6. [Expected Output](#expected-output)
7. [What Is Not Undone](#what-is-not-undone)
8. [Troubleshooting](#troubleshooting)

---

## Overview

**DESTRUCTIVE.** Stage 11 returns Catalyst Center to the state it was in
before stages 01–09 ran: it deletes the sites, devices, discovery jobs,
credentials, templates, network profile and provisioning records the pipeline
created from `settings.json`, and resets the site settings it set. Its first
task stops the run, before anything is read, unless you pass
`-e reset_confirm=RESET_OK` or `-e reset_plan_only=true`.

The `catc_cleanup` role checks its inputs, gets an API token, then reads
Catalyst Center (GETs only) and builds a plan of the objects that **both exist
and match `settings.json`**; then it deletes that plan in reverse dependency
order. A plan-only run
(`-e reset_plan_only=true`) prints the plan and stops — no confirmation
needed. Because the plan only lists objects that still exist, a re-run after a
complete reset reports no changes, and a half-finished run can simply be re-run.

The playbook derives every name the same way stages 01–09 do:

| Input | From `settings.json` |
|---|---|
| Sites | Deepest set level of `HierarchyParent/Area/Bldg/Floor` per entry, plus every parent below `Global` |
| Devices | `device_list` |
| Discovery jobs | The site path of each entry with a `device_list` (stage 04's `discovery_name`) |
| Credentials | `device_credentials` type, description and CLI username |
| Network profile | `network_profile.profile_name` |
| Templates | Stage 06's `projectName` with the files in `git_repo_subfolder` (this repository's copy), both read from `roles/template_gitops/defaults/main.yml` unless the inventory or `-e` overrides them, plus `DayNTemplateNames` |
| Site settings | `network_settings` keys with a value |
| Deployments (reported only) | `DayNTemplateNames` with `DeployTemplate: true` |

`00_site_deploy.yml` does not run this stage.

### Logical Flow Diagram

![Logical Flow](diagrams/11-reset-logical-flow.png)

> Source: [`diagrams/11-reset-logical-flow.drawio`](diagrams/11-reset-logical-flow.drawio). Edit it in draw.io, then re-export the PNG from `docs/`: `drawio --export --format png --scale 2 --border 0 --output diagrams/11-reset-logical-flow.png diagrams/11-reset-logical-flow.drawio`

## Reset Order

| Step | Undoes | Action | Module / API |
|---|---|---|---|
| 1 | 09 Composite deployment | Nothing to delete: a template push is device CLI, Catalyst Center has no undeploy. Targets are reported | — |
| 2 | 08 Provision devices | Un-provision the pipeline's devices (`cleanUpConfig` follows `reset_device_config`, default `true`) | `uri` → `DELETE /dna/intent/api/v1/sda/provisionDevices/{id}` |
| 3 | 07 Network profile | Unassign the profile from the pipeline's sites, then delete it unless another site still uses it | `uri` → `DELETE /dna/intent/api/v1/networkProfilesForSites/{id}/siteAssignments/{siteId}`, `DELETE …/networkProfilesForSites/{id}` |
| 4 | 06 Template GitOps | Delete the synced templates (composites first), then the project once empty | `uri` → `DELETE /dna/intent/api/v1/template-programmer/template/{id}`, `…/project/{id}` |
| 5 | 05 / 04 Assign + discover | Remove the devices from inventory (the site assignment goes with them) | `cisco.dnac.inventory_workflow_manager` `state: deleted` |
| 6 | 04 Discovery | Delete the discovery job | `uri` → `DELETE /dna/intent/api/v1/discovery/{id}` |
| 7 | 03 Credentials | Delete the CLI, SNMPv2c RO/RW and NETCONF global credentials | `cisco.dnac.global_credential_delete` (as stage 03) |
| 8 | 02 Network settings | Reset overrides to inherit — only on sites that are kept; a deleted site takes its settings with it | `uri` → `PUT /dna/intent/api/v1/sites/{id}/{…}Settings` with the attribute `null` |
| 9 | 01 Site hierarchy | Delete floors → buildings → areas, keeping `Global` | `roles/site_hierarchy/tasks/delete_site.yml` (`cisco.catalystcenter.floors/buildings/areas` `state: absent`) |

Every `uri` change that returns a task ID polls `GET /dna/intent/api/v1/task/{taskId}`
(up to 36 × 5 s) and fails on a task error, or when the task has not ended by
then. The [role README](../roles/catc_cleanup/README.md#why-this-order)
explains each module/API choice.

## Scoping — What Is Never Deleted

- A site is deleted only if every child site and every device left on it belong
  to the pipeline. A pre-existing area (for example `Global/PODS` holding other
  pods) is kept automatically, and its ancestors with it. `Global` is never
  deleted. Add more with `reset_keep_sites`.
- Devices: only the management IPs in `device_list`.
- Credentials: only the type + description (+ CLI username) in
  `device_credentials`; a credential assigned at `Global` is kept.
- Network profile: only `network_profile.profile_name`; if it is also assigned
  to a site outside `settings.json` it is only unassigned from ours.
- Templates: only in stage 06's project or a project named in
  `DayNTemplateNames`, named by the template folder or
  `DayNTemplateNames`, or carrying stage 06's description
  (`Template synced from Git …` / `Composite template synced from Git repository`).
  The project is deleted only if nothing else is left in it. System projects
  are never touched.
- Global and default network settings are never changed.

## Running the Playbook

Run it from `Support/Resources/Ansible` so Ansible picks up `ansible.cfg`, the
shared inventory and the vault.

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible

# Read-only: show what would be removed
ansible-playbook playbooks/11_reset.yml -e reset_plan_only=true

# Remove it (Catalyst Center also removes the configuration it put on the switches)
ansible-playbook playbooks/11_reset.yml -e reset_confirm=RESET_OK

# Confirm the reset: the plan is empty
ansible-playbook playbooks/11_reset.yml -e reset_plan_only=true
```

### Switches wiped, stopped or unreachable

With the default `reset_device_config=true`, Catalyst Center must log in to
each switch to remove its configuration. If the switches were wiped or are
down, the un-provision step fails (for example
`NCIM10000: Error while deleting device`). There is nothing left to clean on a
wiped switch, so remove only the Catalyst Center objects:

```bash
# Preview
ansible-playbook playbooks/11_reset.yml -e reset_device_config=false -e reset_plan_only=true

# Remove
ansible-playbook playbooks/11_reset.yml -e reset_device_config=false -e reset_confirm=RESET_OK
```

### Partial reset

```bash
# Keep the credentials and the site hierarchy
ansible-playbook playbooks/11_reset.yml -e reset_confirm=RESET_OK -e reset_skip=credentials,sites

# Keep one site in addition to the automatically kept ones
ansible-playbook playbooks/11_reset.yml -e reset_confirm=RESET_OK \
  -e '{"reset_keep_sites": ["Global/PODS/POD 0"]}'
```

A failed or interrupted run can simply be re-run: the plan only lists objects
that still exist, so finished steps are skipped.

Rebuild afterwards with `ansible-playbook playbooks/00_site_deploy.yml`.

## Options

| Extra var | Default | Effect |
|---|---|---|
| `reset_confirm` | — | Must be `RESET_OK` to change anything |
| `reset_plan_only` | `false` | Read and report only |
| `reset_skip` | none | Comma list of steps to leave alone: `provisioning`, `profiles`, `templates`, `devices`, `discovery`, `credentials`, `network_settings`, `sites`. Sites holding devices that stay are kept, and their setting overrides are reset instead |
| `reset_keep_sites` | none | Site paths (JSON list, or comma list) never deleted, with their parent sites |
| `reset_device_config` | `true` | Let Catalyst Center also remove the configuration it put on the devices (un-provision `cleanUpConfig`, inventory delete `clean_config`); `false` removes only Catalyst Center objects |

Task polling (`catc_cleanup_task_retries` / `catc_cleanup_task_delay`, 36 × 5 s)
and the template ownership signature are role defaults in
[`roles/catc_cleanup/defaults/main.yml`](../roles/catc_cleanup/defaults/main.yml).

## Expected Output

Plan-only run after stages 01–09 (abridged; `Global/PODS` also holds another pod):

```text
TASK [catc_cleanup : Cleanup plan (reverse of stages 09 -> 01)]
  "Mode: PLAN ONLY - nothing will be changed | skipped steps: none | device config cleanup: True",
  "09 composite deployments: nothing to delete in Catalyst Center ... Targets still in inventory: 198.19.1.1, ...",
  "08 un-provision: 198.19.1.1, 198.19.1.2, 198.19.1.3, 198.19.1.4",
  "07 profile unassign: BGP-EVPN-Switching @ Global/PODS/POD 0/Building P0/Floor 1 | profile delete: BGP-EVPN-Switching",
  "06 templates: BGP-EVPN-BUILD.j2, FABRIC-EVPN.j2, ... | projects: Building P0",
  "05/04 devices removed from inventory (site assignment and role go with them): 198.19.1.1, ... 198.19.1.6",
  "04 discovery jobs: Global/PODS/POD 0/Building P0/Floor 1",
  "03 credentials: cliCredential CLI-net-admin, netconfCredential NETCONF-netadmin, snmpV2cRead RO, snmpV2cWrite RW",
  "02 site setting overrides reset to inherit: none | removed with their site: banner, dhcp, dns, ntp, ...",
  "01 sites (deepest first): Global/PODS/POD 0/Building P0/Floor 1, Global/PODS/POD 0/Building P0, Global/PODS/POD 0"

TASK [catc_cleanup : Objects settings.json names but this run keeps]
  "Sites kept: Global/PODS", ...
```

After a complete reset every line reads `none` and an apply run reports
`changed=0`.

## What Is Not Undone

- Catalyst Center clears the configuration it manages on the switches when it
  un-provisions and deletes them (`reset_device_config`, default `true`).
  Template deployments (09 CLI pushes) are not tracked as removable config, so
  whatever its configuration cleanup does not cover stays on the switches.
- Objects `settings.json` no longer names (an old discovery job under a
  different name, a renamed credential) are not found; delete them by hand.
- Stage 03 matches an existing NETCONF credential by port and renames it to the
  `settings.json` description; if one existed on that port before the
  pipeline, the reset deletes it as the pipeline's (unless it is assigned at
  `Global`).

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `11_reset.yml deletes the sites ...` assertion | Add `-e reset_confirm=RESET_OK`, or use `-e reset_plan_only=true` |
| `the role 'catc_common' was not found`, `No inventory was parsed` | Run from `Support/Resources/Ansible`, not from `playbooks/` or the repository root |
| `un-provision <ip> ... failed: NCIM10000: Error while deleting device` | Usually the switch is wiped, stopped or unreachable, so Catalyst Center cannot remove its configuration. Re-run with `-e reset_device_config=false`. If it still fails, read the task in Catalyst Center (Activities → Tasks) |
| `catc_cleanup_sites must list at least one site path, and catc_cleanup_skip may only contain ...` | A typo in `reset_skip` (listed after `got`), or no `settings.json` entry names a site below `Global` |
| A site is listed under **Sites kept** | It has a child site or devices outside `settings.json` (the devices are listed in the same message), or a step was skipped; remove them or accept the site stays |
| A task fails with a Catalyst Center `failureReason` | Read the reason (for example a template still in use); fix it and re-run — finished steps are skipped |
| HTTP 502 on the first GETs | Catalyst Center services are still starting; wait and re-run |
