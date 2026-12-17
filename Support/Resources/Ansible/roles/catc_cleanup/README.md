catc_cleanup
============

Undoes stages 01–09: returns Catalyst Center to the state it was in before the
pipeline ran, for the sites in `catc_cleanup_sites`, by deleting what the
pipeline created from `settings.json`, in reverse dependency order. Called by
[`playbooks/11_reset.yml`](../../playbooks/11_reset.yml), which maps
`settings.json` onto the role inputs. User guide: [docs/11-reset.md](../../docs/11-reset.md).

```text
main.yml      →  validate inputs, get a token, discover, report, apply
discover.yml  →  GETs only: read Catalyst Center and build catc_cleanup_plan —
                 objects that exist AND match settings.json
report.yml    →  print the plan and anything settings.json names but is kept
apply.yml     →  delete the plan, in this order:
  09  nothing (see "What is not undone")
  08  un-provision the devices            DELETE /dna/intent/api/v1/sda/provisionDevices/{id}?cleanUpConfig=
  07  unassign the profile from the sites DELETE /dna/intent/api/v1/networkProfilesForSites/{id}/siteAssignments/{siteId}
      delete the profile                  DELETE /dna/intent/api/v1/networkProfilesForSites/{id}
  06  delete the templates, composites    DELETE /dna/intent/api/v1/template-programmer/template/{id}
      first; then the empty project       DELETE /dna/intent/api/v1/template-programmer/project/{id}
  05/ remove the devices from inventory   cisco.dnac.inventory_workflow_manager state: deleted
  04  (drops the site assignment)
  04  delete the discovery jobs           DELETE /dna/intent/api/v1/discovery/{id}
  03  delete the global credentials       cisco.dnac.global_credential_delete (as stage 03's NETCONF delete)
  02  reset site setting overrides        PUT /dna/intent/api/v1/sites/{id}/{dhcp|dns|ntp|banner|aaa|telemetry|timeZone}Settings
      to inherit (sites that are kept)    with the attribute set to null
  01  delete the sites, deepest first     roles/site_hierarchy/tasks/delete_site.yml (cisco.catalystcenter areas/buildings/floors)
api_call.yml  →  one mutating REST call, then poll GET /dna/intent/api/v1/task/{taskId}
```

Why this order
--------------

Each object is removed before the objects it depends on:
provisioning records and profile assignments reference sites and devices;
the profile binds the composite template; a composite references its member
templates and a project can only go once it is empty; devices hold the site
assignment and were discovered with the credentials; discovery jobs reference
the credentials; a site cannot be deleted while devices or profiles are
assigned to it, and a parent only once its children are gone.

Choice of module or API per step:

- **Sites** reuse stage 01's `delete_site.yml` with a deletion list built here,
  so a site is deleted exactly as `01_site_hierarchy.yml -e state=deleted`
  would — but only the sites that are safe to delete (below).
- **Credentials** use `cisco.dnac.global_credential_delete` by ID, the same
  call stage 03 uses for NETCONF. `device_credential_workflow_manager` is not
  used: its delete path needs the stage 03 payload, which carries the secrets.
- **Devices** use `inventory_workflow_manager` (`state: deleted`), which on
  Catalyst Center ≥ 2.3.7.9 deletes each device by IP with or without
  configuration cleanup and is a no-op for IPs not in the inventory.
- **Provisioning, profiles, templates, discovery, network settings** use
  `ansible.builtin.uri` against the documented REST endpoints (the same family
  stages 02, 08 and 09 use). The workflow-manager modules either act on
  everything a name matches (`network_profile_switching_workflow_manager`
  unassigns every site, `template_workflow_manager` deletes a project with all
  its templates) or require creation-only parameters
  (`discovery_workflow_manager`), so the role deletes by the IDs it discovered.
  `sda_provision_devices` is not used because it defaults to
  `cleanUpConfig: true`.

Scoping: what is never deleted
------------------------------

The plan holds only objects that both exist and match `settings.json`:

| Object | Owned by the pipeline when | Kept when |
|---|---|---|
| Site | a prefix (below `Global`) of a site path in `settings.json` (deepest of HierarchyParent/Area/Bldg/Floor) | it has a child site outside `settings.json`, a device that stays (outside `settings.json`, or `devices` skipped), it is in `catc_cleanup_keep_sites`, or it is an ancestor of a kept site. `Global` is never touched |
| Site setting override | `network_settings` sets that key for the site | the site is deleted (the settings go with it) |
| Device | its management IP is in a `device_list` | — |
| Provisioning record | it belongs to one of those devices | — |
| Discovery job | its name is the site path stage 04 uses | — |
| Credential | same type and description (and CLI username) as `device_credentials` | it is assigned at `Global` |
| Network profile | its name is a `network_profile.profile_name` | it is still assigned to a site outside `settings.json` (only our site assignments are removed) |
| Template | it is in a stage 06 project and either its name comes from the template folder / `DayNTemplateNames`, or its description or a version description matches stage 06's (`catc_cleanup_template_signature`) | — |
| Template project | stage 06's `projectName` or a `DayNTemplateNames` project, and deletable | any template in it is not the pipeline's |

System projects, default and Global settings, other sites, other profiles and
credentials not named in `settings.json` are never read for deletion.

Idempotence
-----------

`apply.yml` only acts on the plan, and the plan only lists objects that still
exist, so a re-run after a complete reset changes nothing. A half-finished run
can be re-run.

What is not undone
------------------

- **09 deployments**: a template push is CLI on the device; Catalyst Center
  has no "undeploy". The deployment history goes with the templates and
  devices; the running configuration stays on the switches.
- **Device configuration from 08**: with the default
  `catc_cleanup_device_config: true` Catalyst Center also removes the
  configuration it put on the devices: un-provision with `cleanUpConfig`, and
  inventory delete with `clean_config` (its delete-with-configuration-cleanup
  API, which a provisioned device requires). `false` removes only the Catalyst
  Center objects and leaves the switches' configuration alone.
- **Objects `settings.json` no longer names** (renamed credentials, an old
  discovery job under another name): the role only knows the current file.

Role Variables
--------------

| Variable | Default | Description |
|---|---|---|
| `catc_cleanup_sites` | `[]` | Site paths to clean (required) |
| `catc_cleanup_device_ips` | `[]` | Device management IPs |
| `catc_cleanup_discovery_names` | `[]` | Discovery job names |
| `catc_cleanup_credentials` | `[]` | `{type, description, username}`; type is the `/v2/global-credential` key (`cliCredential`, `snmpV2cRead`, `snmpV2cWrite`, `netconfCredential`) |
| `catc_cleanup_profiles` | `[]` | Switching network profile names |
| `catc_cleanup_template_projects` | `[]` | `{project, templates: [names]}` |
| `catc_cleanup_network_settings` | `[]` | `{site, keys: [settings.json network_settings keys]}` |
| `catc_cleanup_deployments` | `[]` | `{template, project, targets}`, reported only |
| `catc_cleanup_plan_only` | `false` | Read and report only |
| `catc_cleanup_skip` | `[]` | Steps to leave alone: `provisioning`, `profiles`, `templates`, `devices`, `discovery`, `credentials`, `network_settings`, `sites` |
| `catc_cleanup_keep_sites` | `[]` | Site paths never deleted (with their ancestors) |
| `catc_cleanup_device_config` | `true` | Also clean the configuration Catalyst Center put on the devices (un-provision `cleanUpConfig`, inventory delete `clean_config`) |
| `catc_cleanup_template_signature` | `^(Composite t\|T)emplate synced from ` | Stage 06 template description |
| `catc_cleanup_task_retries` / `_delay` | `36` / `5` | Task polling |

Connection: `catc_host`, `catc_port`, `catc_verify`, `catc_username`,
`catc_password` (vault). The calling play sets `module_defaults` for
`cisco.catalystcenter.areas/buildings/floors`,
`cisco.dnac.inventory_workflow_manager` and `cisco.dnac.global_credential_delete`.

Requirements
------------

cisco.catalystcenter 2.1.3 and cisco.dnac 6.46.0 (`requirements.yml`),
Catalyst Center 2.3.7.9 or later (the v1 sites, site settings and
`networkProfilesForSites` APIs need 2.3.7.6; device deletion with
configuration cleanup needs 2.3.7.9), and the `site_hierarchy` role.

Adapted from the `catc_cleanup` role of the ansible-swim-as-code campus-evpn
pipeline.
