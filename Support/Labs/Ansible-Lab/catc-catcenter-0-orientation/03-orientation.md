# Orientation — Install Ansible and Bootstrap the Vault

In this section we clone the lab repository onto the Script Server, run the bundled `install-ansible.sh` bootstrap script, and create the Ansible Vault password file that every playbook in the lab will use to decrypt its credentials.

> [!IMPORTANT]
> All commands run inside the SSH session you opened in [the previous section](./02-preparation.md): `ssh root@198.18.133.28`.

## Step 1 — Clone the Repository

```bash
cd ~
git clone https://github.com/kebaldwi/TECOPS-2599.git
cd TECOPS-2599/Support/Resources/Ansible
ls
```

```text
ansible.cfg     group_vars          playbooks   requirements.txt
config-backups  install-ansible.sh  README.md   requirements.yml
docs            inventory.yml       Recordings  roles
```

This folder is a single Ansible project. Every playbook shares the same `ansible.cfg`, `inventory.yml` and vault (under `group_vars/all/`). The numbered playbooks (`00_site_deploy.yml`, then `01_site_hierarchy.yml` through `10_backup_configs.yml`) live in `playbooks/`, each one runs a role from `roles/`, and the per-stage documentation lives in `docs/`. You will run every command in this lab from this folder. The `README.md` here is the [as-built reference](../../../Resources/Ansible/README.md) we link to from every module — bookmark it.

## Step 2 — Run the Bootstrap Script

`install-ansible.sh` automates the full installation of Python 3.10, the venv, Ansible, and every Cisco collection in a single step. It leaves the Script Server's system `python3` at the Ubuntu default, which `apt` depends on.

```bash
chmod +x install-ansible.sh
./install-ansible.sh
```

The script performs the following actions:

| Step | Action |
|------|--------|
| 0 | Checks that system `python3` is the Ubuntu default (3.8 on 20.04) and repairs it only if the base image repointed it |
| 1 | `apt update` |
| 2 | Builds Python 3.10 from source if it is missing (called as `python3.10`, never as the system `python3`) |
| 3 | Creates an isolated venv at `~/tecops-venv` and adds activation to `~/.bashrc` |
| 4 | Installs `ansible >= 9.0, < 10` (ansible-core 2.16) into the venv |
| 5 | Installs Python SDKs: `catalystcentersdk`, `dnacentersdk`, `github-clone` |
| 6 | Installs Ansible Galaxy collections: `cisco.catalystcenter`, `cisco.dnac`, `ansible.utils`, `community.general`, `cisco.ios`, `cisco.nxos` |
| 7 | Verifies `~/.vault_pass` permissions if it already exists |
| 8 | Prints a verification summary and fails if system `python3` is no longer the Ubuntu default |

Expect the run to take a few minutes (mostly downloading packages and SDK wheels). When it finishes you will see a green-tick verification block listing every component installed.

## Step 3 — Activate the venv

After the script completes, activate the venv in your **current** shell:

```bash
source ~/tecops-venv/bin/activate
```

Your prompt now starts with `(tecops-venv)`. Future SSH sessions will activate the venv automatically because the script appended the activation line to `~/.bashrc`.

Verify the toolchain:

```bash
ansible --version
# Expect: ansible [core 2.16.x], python version 3.10.x

ansible-galaxy collection list cisco.catalystcenter
# Expect: cisco.catalystcenter 2.1.3

ansible-galaxy collection list cisco.dnac
# Expect: cisco.dnac 6.46.x or newer
```

## Step 4 — Create the Vault Password File

All playbooks use **Ansible Vault** to protect Catalyst Center and device credentials at rest. They share one vault file, `group_vars/all/vault.yml`, which is encrypted with a master password — that password lives in `~/.vault_pass`. `ansible.cfg` points `vault_password_file` at `~/.vault_pass`, so you never pass `--vault-password-file` on the command line.

Pick a password (anything will do for the lab; this is local to the Script Server). Then:

```bash
echo 'YourVaultPassword' > ~/.vault_pass
chmod 600 ~/.vault_pass
ls -l ~/.vault_pass
# Expect: -rw------- 1 root root ...
```

> [!IMPORTANT]
> The `chmod 600` is **mandatory**. Ansible will refuse to use the file if its permissions are world-readable (`ssh-agent` style protection). If you forget this, every playbook will exit immediately with a `vault password file is world-readable` error.

## Step 5 — Verify a Playbook Loads

Quick smoke test — without running it, ask Ansible to syntax-check the first playbook in the suite:

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
ansible-playbook --syntax-check playbooks/01_site_hierarchy.yml
# Expect: playbook: playbooks/01_site_hierarchy.yml
```

If syntax check passes, the venv, collections, roles path, and inventory are all wired up correctly. We're ready to set up the shared vault credentials in the next section.

## Recap

What you have now on the Script Server:

* `~/TECOPS-2599/` — the lab repository checked out fresh from GitHub
* `~/tecops-venv/` — isolated Python 3.10 venv with Ansible 9 and all Cisco collections
* `~/.vault_pass` — `0600`-protected master vault password
* `~/.bashrc` — auto-activates the venv on every new SSH session

> [**Next Section**](./04-labsetup.md)

> [**Return to LAB Menu**](../README.md)
