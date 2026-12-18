# 10 — Backup My Configs

> Playbook: [playbooks/10_backup_configs.yml](../playbooks/10_backup_configs.yml)  
> Role: [roles/config_backup/](../roles/config_backup/) (tasks/timestamp.yml, tasks/iosxe.yml, tasks/nxos.yml, tasks/prune.yml, defaults/main.yml)  
> Hosts: `localhost`, then groups `iosxe` and `nxos` (under `lab_devices`) in the shared [inventory.yml](../inventory.yml)

## Overview
This workflow backs up `show running-config` from the lab network devices and stores the output on the Ansible controller. It is not part of [playbooks/00_site_deploy.yml](../playbooks/00_site_deploy.yml); run it on its own.

What it does:

| Capability | Details |
|---|---|
| Multi-platform backup | Supports IOS-XE and NX-OS groups in the same workflow |
| Timestamped archive | Each run writes to `config-backups/<YYYYMMDD-HHMMSS>/` in `Support/Resources/Ansible` |
| Auto-retention pruning | Keeps only the most recent `backup_retention_count` runs |
| Secure credential handling | Uses the shared `group_vars/all/vault.yml` with Ansible Vault |
| Controller-local storage | Writes files with `delegate_to: localhost` |

## API Endpoints and Modules Summary

### Modules Summary

| Collection | Module | Purpose in this playbook | Module Docs |
|---|---|---|---|
| cisco.ios | ios_command | Collect running configuration from IOS-XE devices | cisco.ios >= 4.0.0: [ios_command](https://galaxy.ansible.com/ui/repo/published/cisco/ios/content/module/ios_command/) |
| cisco.nxos | nxos_command | Collect running configuration from NX-OS devices | cisco.nxos >= 5.0.0: [nxos_command](https://galaxy.ansible.com/ui/repo/published/cisco/nxos/content/module/nxos_command/) |
| ansible.builtin | copy | Write collected configs to timestamped files on localhost | ansible-core: [copy](https://docs.ansible.com/ansible/latest/collections/ansible/builtin/copy_module.html) |
| ansible.builtin | find, file | Retention and directory lifecycle on backup storage | ansible-core: [find](https://docs.ansible.com/ansible/latest/collections/ansible/builtin/find_module.html), [file](https://docs.ansible.com/ansible/latest/collections/ansible/builtin/file_module.html) |

### Endpoint/Transport Summary by Phase

| Phase | Transport | Endpoint/Command | Why it is used | API Docs |
|---|---|---|---|---|
| IOS-XE collection | network_cli over SSH | show running-config | Retrieve current device configuration text | N/A (CLI workflow, no Catalyst Center API endpoint) |
| NX-OS collection | network_cli over SSH | show running-config | Retrieve current device configuration text | N/A (CLI workflow, no Catalyst Center API endpoint) |
| Local archive write | localhost filesystem | config-backups/<timestamp>/<hostname>.cfg | Persist per-device backup artifacts | N/A (local filesystem operation) |

### Notes

- This workflow does not call Catalyst Center REST APIs.
- Device interaction is CLI-based using network collections over SSH.

## Prerequisites

| Requirement | Version |
|---|---|
| Python | 3.9+ (tested on 3.13) |
| Ansible | 2.15+ |
| `cisco.ios` collection | `>=4.0.0` |
| `cisco.nxos` collection | `>=5.0.0` |
| `paramiko` pip package | `>=2.11` |
| `ansible-pylibssh` pip package | `>=1.4.0` |

Install required collections (shared `requirements.yml`, from the Ansible root):

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
ansible-galaxy collection install -r requirements.yml
```

Install required Python packages:

> **macOS (Apple Silicon / Homebrew) — Important:** `ansible-pylibssh` must be compiled against the Homebrew `libssh` library. A plain `pip install ansible-pylibssh` will fail with `libssh/libssh.h file not found` because the compiler cannot find the Homebrew headers at their non-standard path. Always install it with the flags below:

```bash
brew install libssh
CFLAGS="-I/opt/homebrew/include" LDFLAGS="-L/opt/homebrew/lib" pip install ansible-pylibssh
```

On Linux or if `libssh` headers are on the default system path (shared `requirements.txt`, from the Ansible root):

```bash
pip install -r requirements.txt
```

## Directory Structure

Stage 10 files inside the shared Ansible project:

```text
Support/Resources/Ansible/
├── ansible.cfg                 # shared; vault_password_file=~/.vault_pass, [persistent_connection] for network_cli
├── inventory.yml               # shared; lab_devices → iosxe / nxos
├── requirements.yml            # shared Ansible Galaxy collections
├── requirements.txt            # shared Python pip packages
├── group_vars/
│   └── all/
│       ├── vault.yml           # shared encrypted vault (git-ignored)
│       └── vault.yml.example
├── playbooks/
│   └── 10_backup_configs.yml   # main playbook
├── roles/
│   └── config_backup/
│       ├── defaults/
│       │   └── main.yml        # backup_root_dir, backup_retention_count, backup_output_dir
│       └── tasks/
│           ├── timestamp.yml   # shared run timestamp (localhost)
│           ├── iosxe.yml       # IOS-XE backup
│           ├── nxos.yml        # NX-OS backup
│           └── prune.yml       # retention pruning
├── config-backups/             # backup output (default backup_root_dir)
└── docs/
    ├── 10-backup-configs.md    # this file
    └── diagrams/
        ├── 10-backup-configs-logical-flow.drawio  # draw.io source — edit in draw.io, then re-export the PNG
        └── 10-backup-configs-logical-flow.png     # rendered diagram (embedded below)
```

Links: [ansible.cfg](../ansible.cfg) · [inventory.yml](../inventory.yml) · [vault.yml.example](../group_vars/all/vault.yml.example) · [requirements.yml](../requirements.yml) · [requirements.txt](../requirements.txt) · [10_backup_configs.yml](../playbooks/10_backup_configs.yml) · [config_backup/defaults/main.yml](../roles/config_backup/defaults/main.yml) · [config_backup/tasks/](../roles/config_backup/tasks/)

## Installation

1. Open the Ansible root (`Support/Resources/Ansible`).
2. Install collections.
3. Create and encrypt the shared `group_vars/all/vault.yml` (once for all stages; skip if it already exists).
4. Run the playbook.

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
ansible-galaxy collection install -r requirements.yml
cp group_vars/all/vault.yml.example group_vars/all/vault.yml
# edit the placeholder values
ansible-vault encrypt group_vars/all/vault.yml
head -1 group_vars/all/vault.yml   # Expect: $ANSIBLE_VAULT;1.1;AES256
```

`ansible.cfg` reads the vault password from `~/.vault_pass`. If it does not exist yet: `echo 'YourVaultPassword' > ~/.vault_pass && chmod 600 ~/.vault_pass`.

## Configuration

Device connection settings live in the shared `inventory.yml` under `lab_devices` (groups `iosxe` and `nxos`, which also set `ansible_network_os`). Backup settings are role defaults in `roles/config_backup/defaults/main.yml`; override them in `inventory.yml` or with `-e`.

| Variable | Where | Default | Description |
|---|---|---|---|
| `ansible_connection` | `inventory.yml` (`lab_devices`) | `ansible.netcommon.network_cli` | CLI transport for network devices |
| `ansible_user` | `inventory.yml` (`lab_devices`) | `{{ vault_device_username }}` | Device login username from vault |
| `ansible_password` | `inventory.yml` (`lab_devices`) | `{{ vault_device_password }}` | Device login password from vault |
| `ansible_become` | `inventory.yml` (`lab_devices`) | `true` | Enable privilege escalation |
| `ansible_become_method` | `inventory.yml` (`lab_devices`) | `enable` | Network enable method |
| `ansible_become_password` | `inventory.yml` (`lab_devices`) | `{{ vault_device_enable_password }}` | Enable password from vault |
| `backup_root_dir` | role defaults | `{{ inventory_dir }}/config-backups` (`Support/Resources/Ansible/config-backups`) | Parent directory for backup artifacts |
| `backup_retention_count` | role defaults | `3` | Number of newest timestamped backup folders to keep |
| `backup_output_dir` | role defaults | `{{ backup_root_dir }}/{{ hostvars['localhost']['backup_timestamp'] }}` | Per-run folder for the `.cfg` files; derived from the timestamp, normally left as is |

## Input Data Structure

Shared `group_vars/all/vault.yml` keys used by this workflow:

```yaml
vault_device_username: "netadmin"
vault_device_password: "<device-password>"
vault_device_enable_password: "<enable-password>"
```

## How It Works

![Logical Flow](diagrams/10-backup-configs-logical-flow.png)

> Source: [`diagrams/10-backup-configs-logical-flow.drawio`](diagrams/10-backup-configs-logical-flow.drawio). Edit it in draw.io, then re-export the PNG from `docs/`: `drawio --export --format png --scale 2 --border 0 --output diagrams/10-backup-configs-logical-flow.png diagrams/10-backup-configs-logical-flow.drawio`

1. Builds one run timestamp using controller time (`roles/config_backup/tasks/timestamp.yml`, play 1 on localhost). Both device plays read it through `hostvars['localhost']['backup_timestamp']`, so all files of a run share one folder.
2. Creates `config-backups/<timestamp>/` (`backup_output_dir`, under `backup_root_dir`) on localhost, once per device play (`run_once`); the NX-OS play finds it already there.
3. Runs `show running-config` over SSH on each IOS-XE host (play 2, `iosxe.yml`), then on each NX-OS host (play 3, `nxos.yml`). The login comes from the shared `group_vars/all/vault.yml` (Ansible loads it automatically).
4. In the same play, writes one output file per host, with two header lines (`! Host:`, `! Collected:`) and mode `0600`:
   `config-backups/<timestamp>/<inventory_hostname>.cfg`
5. Lists the folders in `backup_root_dir`, newest first by modification time, and marks all but the newest `backup_retention_count` for pruning (`prune.yml`, at the end of the NX-OS play).
6. Deletes the marked folders, if there are any. Pruning runs only when the NX-OS play has hosts, so a `--limit` without NX-OS hosts skips it.

Notes:

> File writes use `ansible.builtin.copy` delegated to localhost.

> Command collection tasks set `changed_when: false` for cleaner idempotent output.

## Running the Playbook

Run every command from the Ansible root. `ansible.cfg` supplies the inventory and the vault password file.

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
```

Back up all hosts:

```bash
ansible-playbook playbooks/10_backup_configs.yml
```

Keep `localhost` in any `--limit`: play 1 sets the backup timestamp on localhost, and without it the device plays fail.

Back up only IOS-XE hosts (pruning runs in the NX-OS play, so it is skipped):

```bash
ansible-playbook playbooks/10_backup_configs.yml --limit localhost,iosxe
```

Back up only NX-OS hosts:

```bash
ansible-playbook playbooks/10_backup_configs.yml --limit localhost,nxos
```

Back up a single host (Spine01 is an IOS-XE host, so pruning is skipped):

```bash
ansible-playbook playbooks/10_backup_configs.yml --limit localhost,Spine01
```

Syntax check:

```bash
ansible-playbook playbooks/10_backup_configs.yml --syntax-check
```

## Debug Mode

Increase verbosity:

```bash
ansible-playbook playbooks/10_backup_configs.yml -vvv
```

## Expected Output

```text
PLAY [Initialize shared backup timestamp] **************************************
TASK [config_backup : Set shared backup timestamp] *****************************
ok: [localhost]

PLAY [Backup running-config from IOS-XE devices] *******************************
TASK [config_backup : Ensure timestamped backup directory exists on controller] ***
changed: [Spine01 -> localhost]
TASK [config_backup : Collect running configuration from IOS-XE] ***************
ok: [Spine01]
...
TASK [config_backup : Save IOS-XE config to local backup file] *****************
changed: [Spine01 -> localhost]

PLAY [Backup running-config from NX-OS devices] ********************************
...
TASK [config_backup : Find timestamped backup directories on controller] *******
...
TASK [config_backup : Build list of old backup directories to prune] ***********
...
TASK [config_backup : Remove pruned backup directories from controller] ********
...
PLAY RECAP *********************************************************************
localhost : ok=1 changed=0 failed=0
Spine01 : ok=3 changed=2 failed=0
Core-02 : ok=2 changed=1 failed=0
```

## Troubleshooting

| Symptom | Likely Cause | Resolution |
|---|---|---|
| `Decryption failed` | Wrong vault password | Verify the `~/.vault_pass` value and re-run |
| `Collection not found` | Missing Galaxy collections | Install with `ansible-galaxy collection install -r requirements.yml` |
| `transport shut down or saw EOF` | `ansible-pylibssh` not installed — `network_cli` fell back to paramiko, which cannot open interactive PTY shells to Cisco devices on Python 3.13 | Install `ansible-pylibssh` with Homebrew headers: `brew install libssh && CFLAGS="-I/opt/homebrew/include" LDFLAGS="-L/opt/homebrew/lib" pip install ansible-pylibssh` |
| `libssh/libssh.h file not found` during `pip install ansible-pylibssh` | Compiler cannot find Homebrew libssh headers at the non-standard `/opt/homebrew` path | Pass the include/lib paths explicitly: `CFLAGS="-I/opt/homebrew/include" LDFLAGS="-L/opt/homebrew/lib" pip install ansible-pylibssh` |
| Play 1 shows `skipping: no hosts matched`, then the first device task fails on `backup_timestamp` | `--limit` without `localhost`, so the timestamp is never set | Add `localhost` to the limit, for example `--limit localhost,iosxe` |
| Timeout to device | Management IP unreachable | Test connectivity to `ansible_host` and credentials |
| Empty or missing `.cfg` file | Command failed on device | Re-run with `-vvv`, validate SSH and privilege mode |
| Permission error writing backup | Local filesystem permissions | Ensure write access to `backup_root_dir` |
