# Lab Setup — Inventory, Vault, and Running a Playbook

This section explains the **execution pattern** that every later module follows and creates the shared vault that every playbook uses. Once you understand it here, the per-module deploy guides become very short — they are mostly just `ansible-playbook playbooks/<NN>_<name>.yml`, run from the same folder.

## Overview Video

[![Preparing Ansible](https://img.youtube.com/vi/SP1f1ISY76Y/0.jpg)](https://www.youtube.com/watch?v=SP1f1ISY76Y)
> 💡 Tip: Ctrl/Cmd + Click the thumbnail to open the video in a new tab.

## The Repeating Pattern

Every playbook lives in one Ansible project under [`Support/Resources/Ansible`](../../../Resources/Ansible/README.md) and shares its configuration:

```text
Support/Resources/Ansible/
├── ansible.cfg                  # shared config (inventory, roles path, vault password file)
├── inventory.yml                # connection + path variables for every playbook
├── requirements.txt             # Python deps (already satisfied by install-ansible.sh)
├── requirements.yml             # Galaxy collections (already satisfied by install-ansible.sh)
├── group_vars/all/
│   └── vault.yml.example        # template — tells you which credentials are needed
├── playbooks/
│   ├── 00_site_deploy.yml       # runs 01–09 in order
│   └── 01_site_hierarchy.yml … 10_backup_configs.yml
├── roles/
│   ├── catc_common/             # loads and validates settings.json
│   └── <one role per stage>/    # tasks/main.yml (+ included task files), defaults/main.yml
└── docs/                        # as-built documentation per stage + diagrams/
```

To run any playbook you do three things. The first two happen **once**, in this section:

1. Copy `group_vars/all/vault.yml.example` → `group_vars/all/vault.yml` and fill in credentials.
2. Encrypt `group_vars/all/vault.yml` with the master password from `~/.vault_pass`.
3. From `Support/Resources/Ansible`, run the playbook with `ansible-playbook playbooks/<NN>_<name>.yml`.

## The Source of Truth — `settings.json`

The intent that drives every playbook in this suite lives in a single file:

```text
~/TECOPS-2599/Projects/BGP_EVPN/Settings/settings.json
```

This is the same file consumed by the Cisco Workflows track. Each playbook reads it (the path is set once in the shared `inventory.yml` as `settings_json_path`) and acts on the relevant block:

| Block in `settings.json` | Consumed by |
|--------------------------|-------------|
| `HierarchyParent / Area / Bldg / Floor / BldgAddress` | 01 Hierarchy |
| `network_settings` | 02 Settings |
| `device_credentials` / `assign_credentials` | 03 Credentials |
| `device_list` | 04 Discovery, 05 Assign-to-Site, 08 Provision |
| `network_profile` | 07 Network Profile |
| `DayNTemplateNames` | 09 Composite Deploy |

Edit this single file and every downstream playbook will pick up the change on its next run.

## The Vault — Credentials at Rest

`group_vars/all/vault.yml.example` is a YAML file with placeholder values for every variable the playbooks need. Ansible loads `group_vars/all/vault.yml` automatically for every playbook, so no playbook lists it:

```yaml
catc_username: "admin"
catc_password: "your_catc_password_here"
vault_device_username: "admin"
vault_device_password: "your_login_password_here"
vault_device_enable_password: "your_enable_password_here"
# git_token: "your_github_pat_here"
```

The required-variable matrix is:

| Playbook | Required Vault Variables |
|----------|--------------------------|
| 01 Hierarchy | `catc_username`, `catc_password` |
| 02 Settings | `catc_username`, `catc_password` |
| 03 Credentials | `catc_username`, `catc_password` |
| 04 Discovery | `catc_username`, `catc_password` |
| 05 Assign-to-Site | `catc_username`, `catc_password` |
| 06 Templates GitHub | `catc_username`, `catc_password` (+ optional `git_token` for private repos) |
| 07 Network Profile | `catc_username`, `catc_password` |
| 08 Provision Devices | `catc_username`, `catc_password` |
| 09 Composite Deploy | `catc_username`, `catc_password` |
| 10 Backup My Configs | `vault_device_username`, `vault_device_password`, `vault_device_enable_password` |

Stages 04–09 use `dnac_*` connection variables, but `inventory.yml` derives them from `catc_*`, so the vault no longer needs `dnac_username` / `dnac_password`. The `vault_device_*` values are only used by the companion stage 10 backup playbook, which is not part of the lab modules.

For DCLOUD, `catc_username` / `catc_password` are always `admin` / `C1sco12345`.

### Encrypt-in-Place Workflow

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible

# 1. Create plain-text vault from the template
cp group_vars/all/vault.yml.example group_vars/all/vault.yml

# 2. Replace the placeholder values (for DCLOUD: admin / C1sco12345)
nano group_vars/all/vault.yml

# 3. Encrypt it in place — ansible.cfg supplies the master password from ~/.vault_pass
ansible-vault encrypt group_vars/all/vault.yml

# Verify
head -1 group_vars/all/vault.yml
# Expect: $ANSIBLE_VAULT;1.1;AES256
```

You only do this once. Every later module reuses this vault — there is nothing to copy or encrypt in the module deploy guides. To change a value later, run `ansible-vault edit group_vars/all/vault.yml` (or `ansible-vault view` / `ansible-vault rekey`).

> [!TIP]
> `vault.yml` is listed in the repository `.gitignore`. The unencrypted `group_vars/all/vault.yml.example` is committed for documentation. **Never commit a decrypted `vault.yml`.**

## Running a Playbook — The One-Liner

Once `group_vars/all/vault.yml` is encrypted, running a playbook from `~/TECOPS-2599/Support/Resources/Ansible` is always:

```bash
ansible-playbook playbooks/<NN>_<name>.yml
```

`ansible.cfg` supplies the inventory and the vault password file, so `-i inventory.yml` and `--vault-password-file` are not needed. To run stages 01–09 in one go, use `ansible-playbook playbooks/00_site_deploy.yml`; the lab modules run them one at a time.

Useful flags:

| Flag | Purpose |
|------|---------|
| `--check` | Dry-run — show what *would* change without calling CatC |
| `-v` / `-vv` / `-vvv` | Increase verbosity (the third `-v` shows raw HTTP traffic) |
| `--tags <tag>` | Run only tasks with the given tag (rarely needed in this lab) |
| `--limit <host>` | Restrict to a subset of inventory hosts |

### Reading a `PLAY RECAP`

Every successful run finishes with a recap line per host. For Catalyst Center playbooks the only "host" is `catalyst_center` and you want:

```text
PLAY RECAP *********************************************************************
catalyst_center            : ok=12   changed=4    unreachable=0    failed=0    skipped=2
```

* **`ok`** — task ran and target is in desired state (no API change required).
* **`changed`** — task ran and changed state in CatC (e.g. created a site, updated a setting).
* **`unreachable`** — Catalyst Center could not be contacted (VPN down? wrong IP?).
* **`failed`** — module returned an error (look immediately above for the failing task and its `msg:`).

Re-running a successful playbook should always produce `changed=0` — that is *idempotency* in action and is the property that makes Ansible safe to run on a schedule.

## What's Next

You are fully set up. From here, every module follows the same drumbeat:

1. `cd ~/TECOPS-2599/Support/Resources/Ansible` — the same folder for every module.
2. Run the module's playbook from `playbooks/` (it reuses the shared vault you created above).
3. Verify the result in the Catalyst Center UI.

> [**Next Module**](../catc-catcenter-1-hierarchy/01-intro.md)

> [**Return to LAB Menu**](../README.md)
