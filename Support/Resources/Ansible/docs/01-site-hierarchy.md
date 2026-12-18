# 01 - Cisco Catalyst Center Site Hierarchy Automation

> Playbook: [playbooks/01_site_hierarchy.yml](../playbooks/01_site_hierarchy.yml)  
> Role: [roles/site_hierarchy/](../roles/site_hierarchy/) (tasks/main.yml, tasks/create_or_update_site.yml, tasks/delete_site.yml, defaults/main.yml)  
> Shared role: [roles/catc_common/](../roles/catc_common/) (loads and validates settings.json)  
> Collection modules: cisco.catalystcenter.sites_info, areas, buildings, floors

## Overview

This playbook builds or deletes Catalyst Center site hierarchy objects (areas, buildings, floors) from the project settings JSON. It runs two roles: catc_common loads settings.json, then site_hierarchy builds or deletes the sites.

Important behavior:

1. The catc_common role reads settings.json from settings_json_path (inventory.yml default `../../../Projects/BGP_EVPN/Settings/settings.json`, resolved from Support/Resources/Ansible).
2. The site_hierarchy role synthesizes hierarchy paths from these fields in each project entry:
   - HierarchyParent
   - HierarchyArea
   - HierarchyBldg
   - HierarchyFloor
   - HierarchyBldgAddress
3. It computes a depth-sorted path list so parent nodes are always processed before children.
4. It fetches existing Catalyst Center site UUIDs and builds site_id_map.
5. It runs create/update (state=merged) or delete (state=deleted) role task files with include_tasks.

## API Endpoints and Modules Summary

This section summarizes all API actions exercised by this stage 01 workflow, mapped to the Ansible Galaxy modules used.

### Modules Summary

| Collection | Module | Purpose in this playbook | Module Docs |
|---|---|---|---|
| cisco.catalystcenter | sites_info | Read existing site inventory and query newly created site UUID by hierarchy path | cisco.catalystcenter 2.1.3: [sites_info](https://galaxy.ansible.com/ui/repo/published/cisco/catalystcenter/content/module/sites_info/) |
| cisco.catalystcenter | areas | Create, update, and delete area sites | cisco.catalystcenter 2.1.3: [areas](https://galaxy.ansible.com/ui/repo/published/cisco/catalystcenter/content/module/areas/) |
| cisco.catalystcenter | buildings | Create, update, and delete building sites | cisco.catalystcenter 2.1.3: [buildings](https://galaxy.ansible.com/ui/repo/published/cisco/catalystcenter/content/module/buildings/) |
| cisco.catalystcenter | floors | Create, update, and delete floor sites | cisco.catalystcenter 2.1.3: [floors](https://galaxy.ansible.com/ui/repo/published/cisco/catalystcenter/content/module/floors/) |
| ansible.utils | (action plugin dependency) | Required by cisco.catalystcenter action plugin argument validation | ansible.utils >= 2.11.0: [collection](https://galaxy.ansible.com/ui/repo/published/ansible/utils/) |

### Endpoint Summary by Phase

| Phase | Module | HTTP | Endpoint | Why it is used | API Docs |
|---|---|---|---|---|---|
| Phase A (discover existing) | sites_info | GET | /dna/intent/api/v1/sites | Builds initial site_id_map (nameHierarchy -> UUID) before any create/update/delete | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Phase B (post-create UUID resolve) | sites_info | GET | /dna/intent/api/v1/sites?nameHierarchy=<path> | Resolves UUID for newly created site so child sites can use parentId | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Phase B (create area) | areas | POST | /dna/intent/api/v1/areas | Creates new area when path does not exist | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Phase B (update area) | areas | PUT | /dna/intent/api/v1/areas/{id} | Updates existing area when UUID exists | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Phase B (create building) | buildings | POST | /dna/intent/api/v2/buildings | Creates new building with address/country/lat/lon payload | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Phase B (update building) | buildings | PUT | /dna/intent/api/v2/buildings/{id} | Updates existing building metadata | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Phase B (create floor) | floors | POST | /dna/intent/api/v2/floors | Creates new floor (unitsOfMeasure and floorNumber required by payload policy) | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Phase B (update floor) | floors | PUT | /dna/intent/api/v2/floors/{id} | Updates existing floor settings | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Phase C (delete area) | areas | DELETE | /dna/intent/api/v1/areas/{id} | Deletes area site when state=deleted | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Phase C (delete building) | buildings | DELETE | /dna/intent/api/v2/buildings/{id} | Deletes building site when state=deleted | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |
| Phase C (delete floor) | floors | DELETE | /dna/intent/api/v2/floors/{id} | Deletes floor site when state=deleted | CatC 2.3.7.9: [API Reference](https://developer.cisco.com/docs/catalyst-center/2-3-7-9/cisco-catalyst-center-2-3-7-9-api-overview) |

### Notes

- Operations are executed through cisco.catalystcenter modules, not raw URI tasks.
- UUID-based idempotent behavior depends on site_id_map; updates and deletes require id values.
- Deletion uses reversed path order so child endpoints run before parent endpoints.

## Directory Structure

Stage 01 files inside the shared Ansible project (Support/Resources/Ansible/):

```text
Support/Resources/Ansible/
|-- ansible.cfg                      # shared: inventory, roles_path, vault_password_file=~/.vault_pass
|-- inventory.yml                    # shared: host catalyst_center (catc_*, settings_json_path)
|-- requirements.txt                 # shared pip packages
|-- requirements.yml                 # shared Galaxy collections
|-- group_vars/
|   `-- all/
|       |-- vault.yml.example        # shared vault template
|       `-- vault.yml                # local encrypted file (git-ignored)
|-- playbooks/
|   `-- 01_site_hierarchy.yml
|-- roles/
|   |-- catc_common/                 # shared: loads and validates settings.json
|   |   `-- tasks/
|   |       |-- main.yml
|   |       `-- load_settings.yml
|   `-- site_hierarchy/
|       |-- defaults/
|       |   `-- main.yml             # default_building_*, default_floor_*
|       `-- tasks/
|           |-- main.yml
|           |-- create_or_update_site.yml
|           `-- delete_site.yml
`-- docs/
    |-- 01-site-hierarchy.md         # this file
    `-- diagrams/
        |-- 01-site-hierarchy-logical-flow.drawio
        `-- 01-site-hierarchy-logical-flow.png
```

Links: [ansible.cfg](../ansible.cfg) · [inventory.yml](../inventory.yml) · [vault.yml.example](../group_vars/all/vault.yml.example) · [requirements.txt](../requirements.txt) · [requirements.yml](../requirements.yml) · [01_site_hierarchy.yml](../playbooks/01_site_hierarchy.yml) · [catc_common/tasks/load_settings.yml](../roles/catc_common/tasks/load_settings.yml) · [site_hierarchy/tasks/main.yml](../roles/site_hierarchy/tasks/main.yml) · [site_hierarchy/defaults/main.yml](../roles/site_hierarchy/defaults/main.yml)

## Prerequisites

| Requirement | Version |
|---|---|
| Python | 3.9+ |
| Ansible | 2.15+ |
| catalystcentersdk | >=2.3.7.9,<3.0.0 |
| cisco.catalystcenter | 2.1.3 |
| ansible.utils | >=2.11.0 |

Install dependencies (one shared file each, from the Ansible root):

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
pip install -r requirements.txt
ansible-galaxy collection install -r requirements.yml
```

## Configuration

### Inventory

File: [inventory.yml](../inventory.yml) (shared), host catalyst_center

Key variables:

- catc_host, catc_port, catc_version, catc_verify, catc_debug
- settings_json_path (default `../../../Projects/BGP_EVPN/Settings/settings.json`, resolved from Support/Resources/Ansible by the catc_common role)

### Role defaults

File: [roles/site_hierarchy/defaults/main.yml](../roles/site_hierarchy/defaults/main.yml) (override in inventory.yml or with -e)

- default_building_address, default_building_country, default_building_latitude, default_building_longitude
- default_floor_rf_model, default_floor_units_of_measure, default_floor_width, default_floor_length, default_floor_height, default_floor_number

### Credentials (Vault)

All playbooks share one vault, group_vars/all/vault.yml, which Ansible loads automatically. ansible.cfg points vault_password_file at ~/.vault_pass, so no password flag is needed. Set it up once (skip this if you already created it for another stage):

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
cp group_vars/all/vault.yml.example group_vars/all/vault.yml
# edit the placeholder values
ansible-vault encrypt group_vars/all/vault.yml
head -1 group_vars/all/vault.yml   # Expect: $ANSIBLE_VAULT;1.1;AES256
```

If ~/.vault_pass does not exist yet: `echo 'YourVaultPassword' > ~/.vault_pass && chmod 600 ~/.vault_pass`.

Keys used by this stage:

```yaml
catc_username: "admin"
catc_password: "your_catc_password_here"
```

## Input Data (settings.json)

The site_hierarchy role consumes settings_data.project[] (loaded by catc_common) and synthesizes site_data.project[] entries. It does not require SiteType in the source JSON.

Expected source fields per project entry:

- HierarchyParent (optional, defaults to Global)
- HierarchyArea
- HierarchyBldg
- HierarchyFloor
- HierarchyBldgAddress (optional)

Synthesis behavior:

1. If HierarchyArea exists, emits an area path.
2. If HierarchyArea + HierarchyBldg exist, emits a building path.
3. If HierarchyArea + HierarchyBldg + HierarchyFloor exist, emits a floor path.
4. Duplicate paths are deduplicated first-seen wins.

## Task Components

### Logical Flow Diagram

The execution flow below matches the current task orchestration in playbooks/01_site_hierarchy.yml and roles/site_hierarchy/tasks/*.yml (its step numbers follow the Main Playbook Flow list below: roles/catc_common finds and loads settings.json in step 1, with the step 2 check inside the Load box, before site_hierarchy starts at step 3).

![Logical flow for site hierarchy automation](diagrams/01-site-hierarchy-logical-flow.png)

Source file: [diagrams/01-site-hierarchy-logical-flow.drawio](diagrams/01-site-hierarchy-logical-flow.drawio) (edit it in draw.io)

Re-export the PNG (from docs/): `drawio --export --format png --scale 2 --border 0 --output diagrams/01-site-hierarchy-logical-flow.png diagrams/01-site-hierarchy-logical-flow.drawio`

### Main Playbook Flow (playbooks/01_site_hierarchy.yml)

1. catc_common: check that settings_json_path is set, resolve it and load settings JSON.
2. catc_common: validate project key is present and non-empty.
3. site_hierarchy (tasks/main.yml): synthesize normalized site_data.project records.
4. Build lookup maps:
   - site_type_map
   - building_info_map
   - floor_info_map
5. Generate all_site_paths including intermediate nodes (depth >= 2).
6. Build site_configs_list payloads.
7. Phase A: Query existing sites with cisco.catalystcenter.sites_info and build site_id_map.
8. Phase B (state=merged): include_tasks create_or_update_site.yml (roles/site_hierarchy/tasks/) in shallow-to-deep order.
9. Phase C (state=deleted): include_tasks delete_site.yml (roles/site_hierarchy/tasks/) in deep-to-shallow order.

### Create/Update Task File (roles/site_hierarchy/tasks/create_or_update_site.yml)

Per-site responsibilities:

1. Extract _type, _name, _parent from site_config.
2. Derive _path, _parent_id, _exists, _site_id from site_id_map.
3. Dispatch module by type:
   - area -> cisco.catalystcenter.areas
   - building -> cisco.catalystcenter.buildings
   - floor -> cisco.catalystcenter.floors
4. Create path if missing (state: present without id).
5. Update path if existing (state: present with id).
6. After create, query UUID with sites_info nameHierarchy (up to 10 retries, 3 seconds apart).
7. Update site_id_map immediately so child iterations can use parent IDs.

### Delete Task File (roles/site_hierarchy/tasks/delete_site.yml)

Per-site responsibilities:

1. Extract _type, _name, _parent.
2. Derive _path, _exists and _site_id from site_id_map.
3. If the site exists (_exists), delete it with the matching module (state: absent) and id; otherwise skip it.

Deletion order is controlled by the caller (roles/site_hierarchy/tasks/main.yml) using reverse list traversal, so children are deleted before parents.

## Running

Run every command from the Ansible root. ansible.cfg supplies the inventory and the vault password file.

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
```

### Create/Update (default)

```bash
ansible-playbook playbooks/01_site_hierarchy.yml
```

### Delete

```bash
ansible-playbook playbooks/01_site_hierarchy.yml -e state=deleted
```

### Override settings path

A relative path is resolved from Support/Resources/Ansible.

```bash
ansible-playbook playbooks/01_site_hierarchy.yml \
  -e settings_json_path=/absolute/path/to/settings.json
```

### Debug mode

```bash
ansible-playbook playbooks/01_site_hierarchy.yml -e catc_debug=true
```

### All stages

[playbooks/00_site_deploy.yml](../playbooks/00_site_deploy.yml) runs stages 01–09 in order:

```bash
ansible-playbook playbooks/00_site_deploy.yml
```

## Notes and Limits

- cisco.catalystcenter modules used here do not support Ansible check mode.
- Top-level root Global is not created by this playbook (depth 1 is skipped).
- For floors, units_of_measure defaults from default_floor_units_of_measure in roles/site_hierarchy/defaults/main.yml and maps to unitsOfMeasure in module calls.
- If a path has no entry in site_type_map (for example an intermediate path such as Global/PODS), roles/site_hierarchy/tasks/main.yml infers the site type from the upper-cased site name:
  - starts with FLOOR, FL followed by -, _, a space or a digit, or F followed by a digit (for example FL-2, FL3, F1) -> floor
  - starts with BUILDING or BLDG -> building
  - otherwise -> area
- state accepts merged (the default) or deleted. Any other value runs neither Phase B nor Phase C, but the final message still reports "Successfully provisioned".

## Troubleshooting

| Symptom | Likely Cause | Resolution |
|---|---|---|
| Authentication failed | Invalid credentials | Correct catc_username/catc_password with `ansible-vault edit group_vars/all/vault.yml` |
| Parent site not found / parentId missing | Parent path has no UUID in site_id_map yet | Verify hierarchy names and order in source data |
| country should not be None | Building metadata missing | Set default_building_* in roles/site_hierarchy/defaults/main.yml (or override in inventory.yml); settings.json supplies only the building address (HierarchyBldgAddress) |
| Floor API validation errors | Missing floor metadata | Verify the default_floor_* values, especially default_floor_units_of_measure and default_floor_number; settings.json supplies only the floor name |
| Collection/SDK import errors | Missing dependencies | Re-run pip and ansible-galaxy installs |
