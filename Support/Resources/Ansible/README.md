# Cisco Catalyst Center — Ansible Automation Suite

> **As-Built Documentation**
> **Authors:** Igor Manassypov — Systems Engineer (imanassy@cisco.com)
> **Copyright © 2024–2026 Cisco Systems, Inc. All rights reserved.**

This document describes the end-to-end Ansible automation suite for provisioning a Cisco Catalyst Center (formerly DNA Center) managed network fabric. The suite is a single Ansible project: nine sequentially-ordered provisioning playbooks (`playbooks/01_…` to `playbooks/09_…`) plus one standalone backup utility (`playbooks/10_backup_configs.yml`) and a reset playbook (`playbooks/11_reset.yml`) that undoes stages 01–09. Each playbook runs its stage role from `roles/` (all but 06 and 10 also use the shared `catc_common` role, which loads `settings.json`), and all of them share one `ansible.cfg`, one `inventory.yml` and one vault. Together they automate the full device onboarding lifecycle — from initial site hierarchy creation through Day-N template deployment.

---

## Getting Started

> **Platform:** Ubuntu 20.04, 22.04 or 24.04 (required — the setup script uses `apt`, and builds Python 3.10 from source if it is missing)
> **Privileges:** A regular user account with `sudo` access

### 1. Clone the Repository

On a dCloud pod that already has `~/TECOPS-2599`, use that checkout. Clone the repository only if it is not already present:

```bash
git clone https://github.com/kebaldwi/TECOPS-2599.git
cd TECOPS-2599/Support/Resources/Ansible
```

### 2. Run the Setup Script

To install Ansible **without registering a Workflows Remote**, use the command for your copy of the installer:

- **Preloaded dCloud Script Server installer with `--register-workflows-remote`:** run `./install-ansible.sh` with no arguments.
- **Installer in this repository:** run `./install-ansible.sh --skip-workflows-remote`. With no arguments this version also attempts Remote registration, which requires a compatible host and staged packages.

Run the command from `Support/Resources/Ansible`. See [Connect a dCloud pod to Cisco Workflows](#connect-a-dcloud-pod-to-cisco-workflows) if the lab also needs a Remote.

What the script does:

| Step | Action |
|------|--------|
| 0 | Checks that system `python3` is the distro default (3.8 on 20.04, 3.10 on 22.04, 3.12 on 24.04). It repairs the link only if the base image repointed it, for example to 3.9 |
| 0a | When registration is enabled in the repository installer, checks the platform, Docker Engine and Compose, and staged packages. Skips registration if the deployment directory already exists |
| 1 | Updates `apt` package lists |
| 1a | Installs Nginx and serves IOS-XE `.bin` files for Catalyst Center SWIM |
| 2 | Builds Python 3.10 from source if `python3.10` is missing. It is called as `python3.10`; no `python` or `python3` alternative is registered |
| 3 | Creates an isolated virtual environment at `~/tecops-venv`, appends activation to `~/.bashrc`, and restricts `pip` to the venv |
| 4 | Installs `ansible>=9.0,<10` (ansible-core 2.16) into the venv |
| 5 | Installs Python SDKs: `catalystcentersdk`, `dnacentersdk`, `github-clone` |
| 6 | Installs Ansible Galaxy collections: `cisco.catalystcenter`, `cisco.dnac`, `ansible.utils`, `community.general`, `cisco.ios`, `cisco.nxos` |
| 7 | Checks for `~/.vault_pass` and enforces `600` permissions |
| 7a | When registration is enabled in the repository installer, registers the Cisco Workflows Automation Remote and starts it with Docker Compose |
| 8 | Prints a verification summary of all installed components, and fails the run if system `python3` is no longer the distro default or cannot import `apt_pkg`/`netifaces` |

> [!WARNING]
> Never repoint `/usr/bin/python3` (for example with `update-alternatives`) and never `pip install` lab dependencies into the system Python. Ubuntu's own tools (`apt`, `add-apt-repository`, the login motd, `unattended-upgrades`) import compiled modules built only for the distro default Python, and fail with `No module named 'apt_pkg'` under any other version. Run lab tooling from `~/tecops-venv` or call `python3.10` explicitly.

After the script completes, activate the venv in your current shell:

```bash
source ~/tecops-venv/bin/activate
```

> New shell sessions activate the venv automatically via `~/.bashrc`.

#### Connect a dCloud pod to Cisco Workflows

1. **Check the Linux host before staging anything.** The pinned 1.4.1 Linux
   x86_64 package runs `register-remote` on the host, before Compose starts.
   That binary requires glibc **2.34 or later**. Run `getconf GNU_LIBC_VERSION`
   on the intended Remote host and confirm Docker Engine and its Compose
   plugin are available. A Script Server on Ubuntu 20.04 (glibc 2.31) cannot
   run this package; Ubuntu 22.04 (glibc 2.35) can. If you see `GLIBC_2.32` or `GLIBC_2.34`
   not found, do not upgrade glibc in place. Keep Ansible on the Script
   Server and use a compatible Linux x86_64 host with network access to both
   the Script Server and the Workflows tenant, or ask the pod administrator
   for a compatible image.
2. In your own Workflows dashboard, create a Remote under **Automation > Targets
   > Remote Targets**, then select **Connect > Generate Package**. On the
   compatible host, stage the official
   `cisco-automation-remote-1.4.1-linux-amd64.tar.gz` and the fresh
   `remotePackage.zip` in
   `Support/Resources/Cisco Workflows/0.0-Workflows-Remote-Bootstrap/`. The
   packages are ignored by Git and must be transferred separately. Keep the
   folder mode `0700` and the ZIP mode `0600`; never commit the ZIP or reuse one
   generated for another Remote.
3. Use the registration flow for your environment:
   - **Compatible pod image with the preloaded registration-only installer:**
     From `Support/Resources/Ansible`, run:

     ```bash
     ./install-ansible.sh --register-workflows-remote \
       "../Cisco Workflows/0.0-Workflows-Remote-Bootstrap/remotePackage.zip"
     ```

     The flag registers and starts the Remote without reinstalling Ansible.
   - **Compatible host using the installer in this repository:** Run
     `./install-ansible.sh` from `Support/Resources/Ansible` to install Ansible
     and register the Remote in the same run. Use `--remote-package <zip>` or
     `--remote-archive <tar.gz>` to override the default paths.
   - **Separate Remote host that does not need Ansible:** Follow
     [Cisco's Docker Compose deployment instructions](https://documentation.meraki.com/Platform_Management/Workflows/Targets/Automation_Remote/Remote_Setup_and_Deployment#Deploy_a_Docker_Compose_Remote)
     to register and start only the Remote.
4. Confirm the Remote is **Connected** in your dashboard (allow up to 10 minutes),
   then remove the staged registration ZIP. If the containers started but the
   Remote does not connect, check outbound TCP `5671` from the Remote host to
   the tenant's regional endpoint.
5. Make the Remote start at boot (once per pod). See
   [Check and start the Workflows Remote](#check-and-start-the-workflows-remote).

The lab installers verify the archive's pinned SHA-256 digest. A failed
attempt can leave the root-owned `/opt/tecops-workflows-remote` directory even
if nothing registered. Neither installer overwrites that directory. Have the
pod administrator inspect it before retrying or changing tenants. Build the
reusable dCloud image without an active registration.

Bind a Unix/Linux Endpoint for the Script Server (`198.18.134.28`) to the
connected Remote and configure its SSH runner account. This is required even
when the Remote and Ansible run on the same host.

#### Check and start the Workflows Remote

Use this on a fresh pod, after a reboot, or whenever a workflow cannot reach the
Script Server. The Remote's containers are defined with `restart: "no"`, so
Docker does not start them at boot: on a fresh pod they are stopped until you
start them or enable the service in step 4.

Run the commands on the Remote host (the Script Server when the Remote runs
there). The deployment folder is root-only, so every command uses `sudo`:

```bash
REMOTE_DIR=/opt/tecops-workflows-remote/xdr-automate-remote
```

1. **Is a Remote registered on this host?**

   ```bash
   sudo test -f "$REMOTE_DIR/ao-remote.env" && echo registered || echo "not registered"
   ```

   `not registered` means this pod has no Remote yet: follow
   [Connect a dCloud pod to Cisco Workflows](#connect-a-dcloud-pod-to-cisco-workflows).
   Registration writes `ao-remote.env`, the `adapter.*.env` files and `secrets/`;
   deregistration removes them.

2. **Check the containers**

   ```bash
   sudo "$REMOTE_DIR/register-remote" -s
   sudo docker compose --project-directory "$REMOTE_DIR" ps -a
   ```

   A running Remote lists `ao-remote` and ten `adapter.*` containers as
   `Up … (healthy)`. `No XDR containers are running`, or `Exited` in the
   `ps -a` output, means they are stopped.

3. **Start the containers**

   ```bash
   sudo docker compose --project-directory "$REMOTE_DIR" up -d
   sudo "$REMOTE_DIR/register-remote" -s
   ```

   Allow about a minute for every container to report `(healthy)`. If `up -d`
   reports `pull access denied for xdr-automate/...`, the Remote's images are not
   on this host; register again with a fresh `remotePackage.zip` (step 1).

4. **Start the Remote at boot (once per pod)**

   ```bash
   systemctl is-enabled workflows-remote.service
   ```

   `enabled` means it is already set up; skip to step 5. Otherwise create the
   service, which runs `docker compose up -d` after Docker starts and leaves
   Cisco's compose files unchanged:

   ```bash
   sudo systemctl enable docker
   sudo tee /etc/systemd/system/workflows-remote.service >/dev/null <<'EOF'
   [Unit]
   Description=Cisco Workflows Automation Remote (Docker Compose)
   Requires=docker.service
   After=docker.service network-online.target
   Wants=network-online.target

   [Service]
   Type=oneshot
   RemainAfterExit=yes
   WorkingDirectory=/opt/tecops-workflows-remote/xdr-automate-remote
   ExecStart=/usr/bin/docker compose up -d
   ExecStop=/usr/bin/docker compose stop
   TimeoutStartSec=300

   [Install]
   WantedBy=multi-user.target
   EOF
   sudo systemctl daemon-reload
   sudo systemctl enable --now workflows-remote.service
   systemctl status workflows-remote.service --no-pager
   ```

   If `command -v docker` is not `/usr/bin/docker`, change the `ExecStart` and
   `ExecStop` paths to match.

5. **Confirm it is connected.** In your Workflows dashboard, **Automation >
   Targets > Remote Targets** should show the Remote as **Connected** within
   10 minutes. The checks above only cover this host. If the containers are
   healthy but the Remote stays **Not Connected**, read the connector log and
   test the path to the tenant's message broker (outbound TCP `5671`):

   ```bash
   sudo docker compose --project-directory "$REMOTE_DIR" logs --tail 100 ao-remote
   sudo grep -h '^AMQP_BROKER=' "$REMOTE_DIR"/*.env
   timeout 5 openssl s_client -connect <broker-host>:5671 -servername <broker-host> </dev/null | head -3
   ```

   Replace `<broker-host>` with the host name from the `AMQP_BROKER` line. A
   certificate chain means the port is reachable; a timeout means a firewall or
   proxy blocks outbound `5671`.

#### Stage IOS-XE images for SWIM

Upload an authorized IOS-XE image to your home directory on the Script Server using SFTP, then publish it from the Script Server:

```bash
sudo install -m 0644 "$HOME/example-image.bin" /var/www/iosxe-images/example-image.bin
curl -I http://127.0.0.1/iosxe-images/example-image.bin
```

Use `http://<script-server-ip>/iosxe-images/example-image.bin` as the Catalyst Center SWIM import URL. Use a basename starting with a letter or digit and containing only letters, digits, dots, underscores or hyphens, with a lowercase `.bin` extension. Verify the image against Cisco's published checksum before importing it.

The endpoint uses **unencrypted HTTP on the isolated dCloud lab network only**. Nginx permits download requests from Catalyst Center (`198.18.129.100`) and localhost; it does not list directories or accept HTTP uploads. If the controller's source IP differs in your pod, update the Nginx `allow` rule before using SWIM. The installer does not change firewall rules or copy any firmware images.

### 3. Create the Vault Password File

All playbooks use Ansible Vault to protect credentials at rest. The vault password file, `~/.vault_pass`, holds the master key that encrypts and decrypts the shared vault. `ansible.cfg` points `vault_password_file` at it, so no `--vault-password-file` flag is needed, and Ansible refuses to run any playbook (even `--syntax-check`) while the file is missing.

Create it once per pod. The command generates a random password and never replaces an existing file, so it is safe to re-run:

```bash
[ -s ~/.vault_pass ] || (umask 077 && openssl rand -base64 32 > ~/.vault_pass)
chmod 600 ~/.vault_pass
```

> [!WARNING]
> Never overwrite or delete `~/.vault_pass` once a vault is encrypted with it: the vault can no longer be decrypted. Both files live on the Script Server's disk, so they survive reboots, `git pull`, branch changes and the repository sync. A brand-new dCloud session built from the original template does not have them: create both again, or save the configured session as your own template.

### 4. Configure the Shared Vault

One vault file, `group_vars/all/vault.yml`, holds the credentials for every playbook. Ansible loads it automatically. Create it once per pod. First check whether it already exists:

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
head -1 group_vars/all/vault.yml   # $ANSIBLE_VAULT;1.1;AES256 = already created, skip this step
```

If it does not exist, copy the example, fill in your values, and encrypt it. On dCloud, use the lab credentials in [DCLOUD.md](../../Labs/DCLOUD.md#access-and-credentials): Catalyst Center `admin`, lab switches `net-admin`.

```bash
cp -n group_vars/all/vault.yml.example group_vars/all/vault.yml
nano group_vars/all/vault.yml            # replace the placeholder values
ansible-vault encrypt group_vars/all/vault.yml
```

| Vault Variable | Used By |
|----------------|---------|
| `catc_username`, `catc_password` | 01–09 and 11 (Catalyst Center API login) |
| `vault_device_username`, `vault_device_password`, `vault_device_enable_password` | 10 Backup My Configs (lab device SSH login) |
| `git_token` (optional) | 06 Template GitOps — only for a private repository or a higher GitHub API rate limit |

Stages 04–09 and 11 use `dnac_*` connection variables. `inventory.yml` derives them from the `catc_*` values, so the vault needs no `dnac_username` or `dnac_password`. Use `ansible-vault edit group_vars/all/vault.yml` to change a value later.

### 5. Run the Playbooks in Order

Run every playbook from this folder (`Support/Resources/Ansible`), so Ansible picks up `ansible.cfg`:

```bash
ansible-playbook playbooks/01_site_hierarchy.yml
ansible-playbook playbooks/02_network_settings.yml
# ... through playbooks/09_deploy_composite_template.yml
```

Or run stages 01–09 in sequence with the orchestrator:

```bash
ansible-playbook playbooks/00_site_deploy.yml
```

Common options: `--check -v` for a dry run, `-e catc_debug=true` for verbose output, `-e state=deleted` to remove what stages 01 and 03 created.

To return Catalyst Center to its state before stages 01–09, preview and then run the reset playbook (see [11 — Reset](#11--reset)):

```bash
ansible-playbook playbooks/11_reset.yml -e reset_plan_only=true
ansible-playbook playbooks/11_reset.yml -e reset_confirm=RESET_OK
``` See [Ordering and Dependencies](#ordering-and-dependencies) for the required execution sequence.

### Project Layout

```
Support/Resources/Ansible/
├── ansible.cfg                  # inventory, roles_path, vault_password_file
├── inventory.yml                # catalyst_center host + lab_devices (iosxe, nxos)
├── group_vars/all/
│   └── vault.yml.example        # copy to vault.yml (git-ignored) and encrypt
├── requirements.yml             # Galaxy collections for every playbook
├── requirements.txt             # Python packages for every playbook
├── install-ansible.sh
├── playbooks/
│   ├── 00_site_deploy.yml       # imports 01–09 in order
│   ├── 01_site_hierarchy.yml
│   ├── 02_network_settings.yml
│   ├── 03_credentials.yml
│   ├── 04_device_discovery.yml
│   ├── 05_assign_to_site.yml
│   ├── 06_sync_templates.yml
│   ├── 07_network_profile.yml
│   ├── 08_provision_devices.yml
│   ├── 09_deploy_composite_template.yml
│   ├── 10_backup_configs.yml
│   └── 11_reset.yml             # DESTRUCTIVE: undoes 01–09 (needs -e reset_confirm=RESET_OK)
├── roles/
│   ├── catc_common/             # loads and validates settings.json (01–05, 07–09, 11)
│   ├── site_hierarchy/          # 01
│   ├── network_settings/        # 02
│   ├── device_credentials/      # 03
│   ├── device_discovery/        # 04
│   ├── site_assignment/         # 05
│   ├── template_gitops/         # 06
│   ├── network_profile/         # 07
│   ├── device_provisioning/     # 08
│   ├── composite_deployment/    # 09
│   ├── config_backup/           # 10
│   └── catc_cleanup/            # 11
├── docs/                        # one document per stage + diagrams/
├── gitops/                      # GitOps Pipeline: gitops-run.sh (called by the Cisco Workflows Dispatcher) and tests
├── config-backups/              # stage 10 output
└── Recordings/
```

Playbooks 01–09 keep only the play definition, the `module_defaults` that pass the Catalyst Center login to the collection modules (every Catalyst Center stage except 08, which uses only REST calls), and their role list. `10_backup_configs.yml` runs its role from three plays, and `11_reset.yml` checks the confirmation and maps `settings.json` before it runs `catc_cleanup`. The tasks live in `roles/<role>/tasks/`. Stage tunables such as polling intervals, template defaults and backup retention live in `roles/<role>/defaults/main.yml`; override them in `inventory.yml` or with `-e`. `settings_json_path` in `inventory.yml` is resolved from this folder, and so is a relative `-e settings_json_path=...` override.

---

## Table of Contents

1. [Project Layout](#project-layout)
2. [Suite Overview](#suite-overview)
3. [Provisioning Workflow](#provisioning-workflow)
4. [Playbook Reference](#playbook-reference)
   - [01 — Site Hierarchy](#01--site-hierarchy)
   - [02 — Network Settings](#02--network-settings)
   - [03 — Device Credentials](#03--device-credentials)
   - [04 — Device Discovery](#04--device-discovery)
   - [05 — Assign to Site](#05--assign-to-site)
   - [06 — Template GitOps](#06--template-gitops)
   - [07 — Network Profile](#07--network-profile)
   - [08 — Provision Devices](#08--provision-devices)
   - [09 — Composite Template Deployment](#09--composite-template-deployment)
   - [10 — Backup My Configs](#10--backup-my-configs)
   - [11 — Reset](#11--reset)
5. [Ansible Module Reference](#ansible-module-reference)
6. [Input Data Sources](#input-data-sources)
7. [Compatibility Matrix](#compatibility-matrix)
8. [Ordering and Dependencies](#ordering-and-dependencies)

---

## Suite Overview

| # | Stage | Playbook | Role | Outcome in Catalyst Center |
|---|-------|----------|------|---------------------------|
| 01 | [Site Hierarchy](docs/01-site-hierarchy.md) | [`01_site_hierarchy.yml`](playbooks/01_site_hierarchy.yml) | [`site_hierarchy`](roles/site_hierarchy/) | Areas, Buildings, and Floors created and fully named |
| 02 | [Network Settings](docs/02-network-settings.md) | [`02_network_settings.yml`](playbooks/02_network_settings.yml) | [`network_settings`](roles/network_settings/) | DHCP, DNS, NTP, time zone, banner, Syslog, SNMP, NetFlow, and AAA applied per-site |
| 03 | [Device Credentials](docs/03-credentials.md) | [`03_credentials.yml`](playbooks/03_credentials.yml) | [`device_credentials`](roles/device_credentials/) | CLI, SNMP v2c R/W, and NETCONF global credentials created; CLI and SNMP credentials assigned to sites |
| 04 | [Device Discovery](docs/04-device-discovery.md) | [`04_device_discovery.yml`](playbooks/04_device_discovery.yml) | [`device_discovery`](roles/device_discovery/) | Devices discovered and added to the CatC Device Inventory |
| 05 | [Assign to Site](docs/05-assign-to-site.md) | [`05_assign_to_site.yml`](playbooks/05_assign_to_site.yml) | [`site_assignment`](roles/site_assignment/) | Devices placed under their designated site in the hierarchy |
| 06 | [Template GitOps](docs/06-template-gitops.md) | [`06_sync_templates.yml`](playbooks/06_sync_templates.yml) | [`template_gitops`](roles/template_gitops/) | Jinja2 and composite templates synced from GitHub into a CatC template project |
| 07 | [Network Profile](docs/07-network-profile.md) | [`07_network_profile.yml`](playbooks/07_network_profile.yml) | [`network_profile`](roles/network_profile/) | Switching Network Profile created and assigned to sites with Day-N templates bound |
| 08 | [Provision Devices](docs/08-provision-devices.md) | [`08_provision_devices.yml`](playbooks/08_provision_devices.yml) | [`device_provisioning`](roles/device_provisioning/) | Devices provisioned to their site via SDA provisionDevices API; site-level settings pushed; idempotent skip for already-provisioned devices; a failed or timed-out task stops the play |
| 09 | [Composite Deployment](docs/09-composite-deployment.md) | [`09_deploy_composite_template.yml`](playbooks/09_deploy_composite_template.yml) | [`composite_deployment`](roles/composite_deployment/) | Composite Day-N templates deployed to managed devices; verification via async task poll; a failed or timed-out device stops the play |
| 10 | [Backup My Configs](docs/10-backup-configs.md) | [`10_backup_configs.yml`](playbooks/10_backup_configs.yml) | [`config_backup`](roles/config_backup/) | Running configurations backed up from all IOS-XE and NX-OS devices via SSH; one timestamped folder per run, with configurable retention |
| 11 | [Reset](docs/11-reset.md) | [`11_reset.yml`](playbooks/11_reset.yml) | [`catc_cleanup`](roles/catc_cleanup/) | DESTRUCTIVE: un-provisions and deletes what 01–09 created, in reverse order (08 → 01; stage 09's template pushes stay on the devices), keeping anything `settings.json` does not name |

---

## Provisioning Workflow

The diagram below shows the end-to-end flow of stages 01-09, which `00_site_deploy.yml` runs in order: the input sources, the order of the playbooks, what each stage leaves in Catalyst Center, and the dependencies between stages. Stages 10 and 11 run separately.

![Provisioning Workflow](docs/diagrams/00-provisioning-workflow.png)

> **Source:** [docs/diagrams/00-provisioning-workflow.drawio](docs/diagrams/00-provisioning-workflow.drawio)

Every stage has its own diagram in [docs/diagrams/](docs/diagrams/), shown in its stage document. Each is a
draw.io file (`.drawio`, the source) with a PNG export on one A4 portrait page. Edit the `.drawio` file in
draw.io (the desktop app or the VS Code extension), then re-export the PNG from `docs/diagrams/`:

```bash
drawio --export --format png --scale 2 --border 0 --output <name>.png <name>.drawio
```

**Legend (shared by all diagrams):**

| Shape and colour | Meaning |
|------------------|---------|
| Purple document | Input data: `settings.json`, inventory and vault, role defaults, GitHub repository |
| White box | Ansible logic: build data, check input |
| Blue box | Catalyst Center API call (collection module or REST) |
| Indigo box | Device CLI over SSH (stage 10) |
| Yellow diamond | Decision |
| Dashed grey frame | Loop: the steps inside repeat once per item |
| Grey-header frame | Role; a blue-header frame is a play (stage 10) |
| Red box | Delete or other destructive step |
| Green box | Result in Catalyst Center, or the finished run |
| Red pill and dashed red arrow | The run stops with an error |

---

## Playbook Reference

### 01 — Site Hierarchy

**Playbook:** [`playbooks/01_site_hierarchy.yml`](playbooks/01_site_hierarchy.yml) | **Role:** [`roles/site_hierarchy`](roles/site_hierarchy/)
**Full documentation:** [docs/01-site-hierarchy.md](docs/01-site-hierarchy.md)
**Minimum CatC:** 2.3.7.6 | **Collection:** `cisco.catalystcenter 2.1.3`

#### Function

Automates the creation, update, and deletion of the Site Hierarchy in Catalyst Center. The hierarchy is the fundamental grouping structure — Areas, Buildings, and Floors — that all subsequent playbooks depend upon for site-scoped operations.

The playbook reads `settings.json`, derives all intermediate path segments from each entry's `HierarchyParent/Area/Bldg/Floor` fields, de-duplicates and depth-sorts the resulting path list, then processes each site via typed collection modules in shallow-to-deep order. New site UUIDs are captured immediately after creation and fed forward to parent resolution for the next iteration.

#### Outcome in Catalyst Center

- Site Hierarchy tree populated with all Areas, Buildings, and Floors defined in `settings.json`
- Each site assigned correct metadata: building address + GPS coordinates, floor dimensions, RF model, and units of measure
- All sites immediately addressable by UUID in subsequent playbooks
- Deletion reverses the order (deepest first) to respect parent-child constraints

| Action | Module / Mechanism |
|--------|-------------------|
| Fetch all existing sites | `cisco.catalystcenter.sites_info` → `site_id_map` |
| Create area | `cisco.catalystcenter.areas` (state: present, no `id:`) |
| Create building | `cisco.catalystcenter.buildings` (state: present, no `id:`) |
| Create floor | `cisco.catalystcenter.floors` (state: present; `unitsOfMeasure` required) |
| Update existing site | Typed module with `id:` resolved from `site_id_map` |
| Delete site | Typed module (state: absent, deepest-first order) |

---

### 02 — Network Settings

**Playbook:** [`playbooks/02_network_settings.yml`](playbooks/02_network_settings.yml) | **Role:** [`roles/network_settings`](roles/network_settings/)
**Full documentation:** [docs/02-network-settings.md](docs/02-network-settings.md)
**Minimum CatC:** 2.3.7.6 | **Collection:** `cisco.catalystcenter 2.1.3`

#### Function

Applies site-scoped network infrastructure settings to each site defined in `settings.json`. Settings include DNS (domain name, primary and secondary server IPs), DHCP server, NTP server list, timezone, message-of-the-day banner, SNMP server, Syslog server, NetFlow collector, and AAA (network and client-and-endpoint; each block is sent only when `settings.json` sets it, so client-and-endpoint AAA can be sent on its own).

The playbook uses a raw `ansible.builtin.uri` call to `PUT /dna/intent/api/v1/network/{siteId}` rather than a collection module, avoiding the `NCND01243: sharedSecret cannot be different` error that Catalyst Center returns when `clientAndEndpoint_aaa` is sent without `network_aaa` to the per-site `PUT /dna/intent/api/v1/sites/{id}/aaaSettings` endpoint; the composite `network/{siteId}` endpoint does not apply that check. After each PUT, the async `executionStatusUrl` is polled until CatC reports `SUCCESS` or `FAILURE`; a `FAILURE`, or a site path that is not in Catalyst Center, stops the play.

#### Outcome in Catalyst Center

- DNS, DHCP, NTP, timezone, banner, SNMP, Syslog, and NetFlow settings visible under **Design → Network Settings → Network** for each targeted site
- AAA (ISE/RADIUS) bound to the site via `clientAndEndpoint_aaa` without triggering the Rhino script type-check error on `retainExistingBanner`
- Settings applied exactly as defined without inheritance side-effects from parent sites

| Action | Module / Mechanism |
|--------|-------------------|
| Authenticate | `ansible.builtin.uri` → `POST /dna/system/api/v1/auth/token` |
| Resolve site path → UUID | `cisco.catalystcenter.sites_info` (Phase A) |
| Apply settings | `ansible.builtin.uri` → `PUT /dna/intent/api/v1/network/{siteId}` |
| Poll execution result | `ansible.builtin.uri` → `GET` the `executionStatusUrl` returned by the PUT |

---

### 03 — Device Credentials

**Playbook:** [`playbooks/03_credentials.yml`](playbooks/03_credentials.yml) | **Role:** [`roles/device_credentials`](roles/device_credentials/)
**Full documentation:** [docs/03-credentials.md](docs/03-credentials.md)
**Minimum CatC:** 2.3.7.6 | **Collection:** `cisco.dnac ≥ 6.7.0`

#### Function

Creates, updates, and deletes global device credentials — CLI (SSH/Telnet), SNMP v2c Read, SNMP v2c Write, and NETCONF — and assigns the CLI and SNMP credentials to sites. CLI and SNMP credentials are handled by the `device_credential_workflow_manager` collection module in a single idempotent call that handles both creation and assignment. NETCONF credentials are managed separately because the workflow manager does not support the NETCONF credential subtype: direct `ansible.builtin.uri` calls create or rename them (the `netconf_credential` module mishandles the HTTP 202 + task ID reply), each task is polled, and a `global_credential_info` re-query resolves the new UUID after each `POST`. NETCONF credentials are global only; they are not assigned to sites.

#### Outcome in Catalyst Center

- CLI, SNMP v2c R/W, and NETCONF global credentials visible under **Design → Credentials**
- CLI and SNMP v2c credentials assigned to the sites named in each entry's `assign_credentials`; Device Discovery (04) uses the global credentials by description
- Deletion removes all matching credentials by description, leaving unmanaged credentials untouched

| Action | Module / Mechanism |
|--------|-------------------|
| Create / update CLI + SNMP v2c | `cisco.dnac.device_credential_workflow_manager` (state: merged) |
| Assign credentials to sites | `cisco.dnac.device_credential_workflow_manager` (`assign_credentials_to_site`) |
| Delete CLI + SNMP v2c | `cisco.dnac.device_credential_workflow_manager` (state: deleted) |
| Query existing NETCONF credentials | `cisco.dnac.global_credential_info` (credentialSubType: NETCONF) |
| Authenticate for the NETCONF calls | `ansible.builtin.uri` → `POST /dna/system/api/v1/auth/token` |
| Create NETCONF credential | `ansible.builtin.uri` → `POST /dna/intent/api/v1/global-credential/netconf`, poll the task, re-query the UUID with `cisco.dnac.global_credential_info` |
| Update NETCONF credential | `ansible.builtin.uri` → `PUT /dna/intent/api/v1/global-credential/netconf` (renames a credential whose port exists with another description), poll the task |
| Delete NETCONF credential | `cisco.dnac.global_credential_delete` (globalCredentialId) |

---

### 04 — Device Discovery

**Playbook:** [`playbooks/04_device_discovery.yml`](playbooks/04_device_discovery.yml) | **Role:** [`roles/device_discovery`](roles/device_discovery/)
**Full documentation:** [docs/04-device-discovery.md](docs/04-device-discovery.md)
**Minimum CatC:** 2.3.7.6 | **Collection:** `cisco.dnac 6.46.0`

#### Function

Submits device discovery jobs to Catalyst Center using management IP addresses from `settings.json`. Each entry's `device_list` field is a comma-separated string of IPs; the playbook splits and trims the list and builds one `MULTI RANGE` discovery job per entry that has a `device_list`. Discovery jobs reference credentials by description (not by secret value), using the global credentials created in stage 03. The `discovery_workflow_manager` module submits the job and polls until the discovery reaches a terminal state.

#### Outcome in Catalyst Center

- Each listed device reachable via the provided management IPs appears in **Provision → Inventory**
- Devices are in `Managed` state with SSH/SNMP/NETCONF reachability confirmed
- Discovery jobs visible under **Tools → Discovery**

| Action | Module / Mechanism |
|--------|-------------------|
| Submit discovery job and poll for completion | `cisco.dnac.discovery_workflow_manager` (state: merged) |

---

### 05 — Assign to Site

**Playbook:** [`playbooks/05_assign_to_site.yml`](playbooks/05_assign_to_site.yml) | **Role:** [`roles/site_assignment`](roles/site_assignment/)
**Full documentation:** [docs/05-assign-to-site.md](docs/05-assign-to-site.md)
**Minimum CatC:** 2.3.7.6 | **Collection:** `cisco.dnac 6.46.0`

#### Function

Assigns discovered devices to their designated sites in the Catalyst Center hierarchy. The playbook reads the same `device_list` fields in `settings.json` that stage 04 uses, groups device IPs by site path, resolves each site path to a UUID via a `site_info` lookup, and calls `assign_device_to_site` once per unique site with the complete IP list for that site.

#### Outcome in Catalyst Center

- Devices appear under their correct site in **Provision → Inventory** (site column populated)
- Devices are eligible for site-scoped provisioning, template deployment, and network profile binding
- Site assignment is a prerequisite for device provisioning (playbook 08) and composite template deployment (playbook 09)

| Action | Module / Mechanism |
|--------|-------------------|
| Resolve site name → UUID | `cisco.dnac.site_info` |
| Assign device IP list to site | `cisco.dnac.assign_device_to_site` |

---

### 06 — Template GitOps

**Playbook:** [`playbooks/06_sync_templates.yml`](playbooks/06_sync_templates.yml) | **Role:** [`roles/template_gitops`](roles/template_gitops/)
**Full documentation:** [docs/06-template-gitops.md](docs/06-template-gitops.md)
**Minimum CatC:** 2.3.7.6 | **Collection:** `cisco.dnac 6.46.0`

#### Function

Implements a GitOps synchronisation workflow between a GitHub repository and a Catalyst Center template project. All content is fetched at runtime via the GitHub REST API — no local repository clone is required. After checking that the repository and branch exist, the playbook discovers all `.j2` (Jinja2) and `.yml` (composite definition) files under a configured subfolder in the repository, fetches each template's last commit (the commit summary it builds from it, `commit_message`, is not sent to Catalyst Center), determines a processing order that guarantees individual templates exist before the composites that reference them, and syncs all templates and composites to Catalyst Center in two ordered `template_workflow_manager` calls.

#### Outcome in Catalyst Center

- All Jinja2 templates under `git_repo_subfolder/` created or updated in the target CatC template project
- Composite templates created with correct `containingTemplates` member lists
- Template descriptions are fixed text: `Template synced from Git <repo> repository, branch <branch>` (composites: `Composite template synced from Git repository`); the git commit summary is not used
- Subsequent runs are idempotent — only changed templates are updated

| Action | Module / Mechanism |
|--------|-------------------|
| Check repository and branch exist | `ansible.builtin.uri` → `GET /repos/{slug}` and `GET /repos/{slug}/branches/{branch}` (stops if either is missing) |
| Fetch repository file tree | `ansible.builtin.uri` → `GET /repos/{slug}/git/trees/{branch}?recursive=1` |
| Fetch raw template and composite files | `ansible.builtin.uri` → `GET raw.githubusercontent.com/{slug}/{branch}/{path}` |
| Fetch last commit metadata | `ansible.builtin.uri` → `GET /repos/{slug}/commits?path={path}&per_page=1&sha={branch}` |
| Fetch commit diff (only when `include_diff_header` is true) | `ansible.builtin.uri` → `GET /repos/{slug}/commits/{sha}` |
| Sync individual Jinja2 templates | `cisco.dnac.template_workflow_manager` (state: merged) |
| Sync composite templates | `cisco.dnac.template_workflow_manager` (state: merged, composite: true) |

---

### 07 — Network Profile

**Playbook:** [`playbooks/07_network_profile.yml`](playbooks/07_network_profile.yml) | **Role:** [`roles/network_profile`](roles/network_profile/)
**Full documentation:** [docs/07-network-profile.md](docs/07-network-profile.md)
**Minimum CatC:** 2.3.7.9 | **Collection:** `cisco.dnac 6.46.0`

#### Function

Creates Switching Network Profiles in Catalyst Center and assigns them to one or more sites with Day-N and/or onboarding templates bound. Network profiles are the mechanism by which Catalyst Center knows which templates to use when provisioning a device at a given site. The `network_profile_switching_workflow_manager` module handles template name resolution, site UUID resolution, profile creation, and site assignment in a single idempotent `state: merged` call.

#### Outcome in Catalyst Center

- Named Switching Network Profile visible under **Design → Network Profiles**
- Profile bound to the specified sites with the configured Day-N template(s) listed
- Profile ready to be selected during device provisioning (playbook 08) and referenced by the composite deployment playbook (09)

| Action | Module / Mechanism |
|--------|-------------------|
| Create, update, and site-assign Switching Network Profile | `cisco.dnac.network_profile_switching_workflow_manager` (state: merged) |

---

### 08 — Provision Devices

**Playbook:** [`playbooks/08_provision_devices.yml`](playbooks/08_provision_devices.yml) | **Role:** [`roles/device_provisioning`](roles/device_provisioning/)
**Full documentation:** [docs/08-provision-devices.md](docs/08-provision-devices.md)
**Minimum CatC:** 2.3.7.6 | **Collection:** none (`ansible.builtin.uri` only)

#### Function

Provisions managed network devices to their designated sites in Catalyst Center using the SDA `provisionDevices` REST API (`POST /dna/intent/api/v1/sda/provisionDevices`). Provisioning is the step that pushes site-level network settings (DNS, NTP, SNMP, syslog, netflow, AAA) configured in playbook 02 onto the physical devices, and creates the CatC-internal provisioning record that links each `networkDeviceId` to its `siteId`. This record is required by the composite template deployment pipeline (playbook 09).

The playbook authenticates once to get a JWT, reads `settings.json`, groups devices by site path, then for each site: resolves the site UUID, resolves device UUIDs per management IP, checks which devices are already provisioned at the site (idempotency), and submits a batched `POST` for the remaining devices (and a `PUT` re-provision for the others when `force_reprovision=true`). The async task returned by CatC is polled per site, and a structured per-site summary is printed; its status is `TIMEOUT` when a task did not finish before polling stopped. The play stops if any task failed or timed out.

#### Outcome in Catalyst Center

- Devices appear in **Provision → Inventory** with a provisioning status of `Success`
- Site-level network settings (DNS, NTP, SNMP, AAA, syslog) applied to device running configuration
- SDA provisioning record created — required for composite template deployment
- Already-provisioned devices are skipped (idempotent); use `force_reprovision=true` to re-trigger

| Action | Module / Mechanism |
|--------|-------------------|
| Authenticate | `ansible.builtin.uri` → `POST /dna/system/api/v1/auth/token` |
| Resolve site UUID | `ansible.builtin.uri` → `GET /dna/intent/api/v1/site?name={path}` |
| Resolve device UUID | `ansible.builtin.uri` → `GET /dna/intent/api/v1/network-device?managementIpAddress={ip}` |
| Check provisioned state | `ansible.builtin.uri` → `GET /dna/intent/api/v1/sda/provisionDevices?siteId={uuid}&limit=500` |
| Provision devices (batch) | `ansible.builtin.uri` → `POST /dna/intent/api/v1/sda/provisionDevices` |
| Re-provision devices (only with `force_reprovision=true`) | `ansible.builtin.uri` → `PUT /dna/intent/api/v1/sda/provisionDevices` |
| Poll async task | `ansible.builtin.uri` → `GET /dna/intent/api/v1/task/{taskId}` (until `endTime` or `isError` is set) |
| Stop on a failed or timed-out task | `ansible.builtin.fail` (`Fail play if any provisioning task failed or timed out`) |

---

### 09 — Composite Template Deployment

**Playbook:** [`playbooks/09_deploy_composite_template.yml`](playbooks/09_deploy_composite_template.yml) | **Role:** [`roles/composite_deployment`](roles/composite_deployment/)
**Full documentation:** [docs/09-composite-deployment.md](docs/09-composite-deployment.md)
**Minimum CatC:** 2.3.7.6 | **Collection:** `cisco.dnac 6.46.0` (named in `module_defaults` only; every call is `ansible.builtin.uri`)

#### Function

Deploys composite Day-N templates to managed devices. A composite template bundles multiple member Jinja2 templates (VRF definitions, loopbacks, overlay, NVE, multicast, etc.) into a single atomic deployment unit. The playbook resolves all required UUIDs from Catalyst Center at runtime — template root UUID, latest committed version UUID, member template UUIDs, and device UUIDs from management IPs — constructs the full `memberTemplateDeploymentInfo` payload, and calls the v2 deploy API (`POST /dna/intent/api/v2/template-programmer/template/deploy`) once per device. Each deploy call is tracked to completion by polling the async task endpoint, and the play stops if any device failed or its task did not finish before polling stopped.

#### Outcome in Catalyst Center

- Composite Day-N templates pushed to each targeted device
- Device running configuration updated with all member template outputs (VRF, NVE, overlay, multicast, loopbacks, etc.)
- Deployment task status and per-device results visible under **Provision → Templates → Template Deployment**
- A failed deploy call, a task that reports `isError` or a `failureReason`, or a task still running when polling stops is listed by device IP and stops the play (`Fail if any device deployment failed`)

| Action | Module / Mechanism |
|--------|-------------------|
| Authenticate | `ansible.builtin.uri` → `POST /dna/system/api/v1/auth/token` |
| Resolve template version UUIDs + member list | `ansible.builtin.uri` → `GET /dna/intent/api/v1/template-programmer/template?projectNames={name}` |
| Fetch composite member template list | `ansible.builtin.uri` → `GET /dna/intent/api/v1/template-programmer/template/{templateId}` |
| Resolve device UUID from management IP | `ansible.builtin.uri` → `GET /dna/intent/api/v1/network-device?managementIpAddress={ip}` |
| Deploy composite template (per device) | `ansible.builtin.uri` → `POST /dna/intent/api/v2/template-programmer/template/deploy` |
| Poll async deploy task | `ansible.builtin.uri` → `GET /dna/intent/api/v1/task/{taskId}` (until `endTime` or `isError` is set) |
| Stop on a failed or timed-out device | `ansible.builtin.fail` (`Fail if any device deployment failed`) |

---

### 10 — Backup My Configs

**Playbook:** [`playbooks/10_backup_configs.yml`](playbooks/10_backup_configs.yml) | **Role:** [`roles/config_backup`](roles/config_backup/)
**Full documentation:** [docs/10-backup-configs.md](docs/10-backup-configs.md)
**Collections:** `cisco.ios ≥ 4.0.0`, `cisco.nxos ≥ 5.0.0`

#### Function

Captures the running configuration of all managed network devices (IOS-XE and NX-OS) via SSH and writes each device's output to a `<hostname>.cfg` file in a timestamped folder on the Ansible controller. A shared timestamp is generated once per run so every file in a single execution shares the same folder name. A configurable retention policy (`backup_retention_count`) automatically removes the oldest backup sets, keeping the `config-backups/` directory bounded in size.

This playbook is **independent of the CatC provisioning workflow** — it can be run at any point and does not interact with Catalyst Center.

#### Outcome

- Running configurations saved to `config-backups/<YYYYMMDD-HHMMSS>/` on the Ansible controller
- One `<inventory_hostname>.cfg` file per device; IOS-XE and NX-OS files share the run's folder
- Oldest backup sets pruned automatically per `backup_retention_count` (default: 3); pruning runs in the NX-OS play, so `--limit iosxe` skips it

| Action | Module / Mechanism |
|--------|-------------------|
| Generate shared timestamp | `ansible.builtin.set_fact` + `lookup('pipe', 'date')` on `localhost` |
| Collect IOS-XE running-config | `cisco.ios.ios_command`; `ansible.builtin.copy` on `localhost` saves the file |
| Collect NX-OS running-config | `cisco.nxos.nxos_command`; `ansible.builtin.copy` on `localhost` saves the file |
| Prune old backup sets | `ansible.builtin.find` + `ansible.builtin.file` (state: absent) |

---

### 11 — Reset

**Playbook:** [`playbooks/11_reset.yml`](playbooks/11_reset.yml) | **Role:** [`roles/catc_cleanup`](roles/catc_cleanup/)
**Full documentation:** [docs/11-reset.md](docs/11-reset.md)
**Minimum CatC:** 2.3.7.9 | **Collections:** `cisco.catalystcenter 2.1.3`, `cisco.dnac 6.46.0`

#### Function

**DESTRUCTIVE.** Returns Catalyst Center to its state before stages 01–09 ran. The playbook derives the same names stages 01–09 use from `settings.json`; the `catc_cleanup` role reads Catalyst Center (GETs only), builds a plan of the objects that both exist and match `settings.json`, prints it, and deletes it in reverse dependency order. It refuses to change anything without `-e reset_confirm=RESET_OK`; `-e reset_plan_only=true` only prints the plan. `00_site_deploy.yml` never runs it.

#### Outcome in Catalyst Center

- Devices un-provisioned and removed from inventory (Catalyst Center also removes the configuration it pushed, unless `-e reset_device_config=false`)
- Network profile unassigned from the sites and deleted; synced templates and their project deleted
- Discovery job and global credentials deleted; site setting overrides reset to inherit on sites that are kept
- Sites deleted deepest first; `Global`, and any site that still holds other sites or devices, are kept
- Template pushes from stage 09 are CLI on the devices and cannot be undone

| Action | Module / Mechanism |
|--------|-------------------|
| Un-provision devices (08) | `ansible.builtin.uri` → `DELETE /dna/intent/api/v1/sda/provisionDevices/{id}` |
| Unassign and delete profile (07) | `ansible.builtin.uri` → `DELETE /dna/intent/api/v1/networkProfilesForSites/...` |
| Delete templates and project (06) | `ansible.builtin.uri` → `DELETE /dna/intent/api/v1/template-programmer/...` |
| Remove devices from inventory (05/04) | `cisco.dnac.inventory_workflow_manager` (state: deleted) |
| Delete discovery job (04) | `ansible.builtin.uri` → `DELETE /dna/intent/api/v1/discovery/{id}` |
| Delete global credentials (03) | `cisco.dnac.global_credential_delete` |
| Reset site setting overrides (02) | `ansible.builtin.uri` → `PUT /dna/intent/api/v1/sites/{id}/{...}Settings` |
| Delete sites (01) | `roles/site_hierarchy/tasks/delete_site.yml` (`cisco.catalystcenter.floors/buildings/areas`) |

---

## Ansible Module Reference

The following table lists every Ansible module used across the suite, the collection it belongs to, where it is used, and the Ansible Galaxy documentation link.

| Module | Collection | Used In | Galaxy Docs |
|--------|-----------|---------|-------------|
| `areas` | `cisco.catalystcenter` | 01 Site Hierarchy, 11 Reset | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/catalystcenter/content/module/areas/) |
| `buildings` | `cisco.catalystcenter` | 01 Site Hierarchy, 11 Reset | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/catalystcenter/content/module/buildings/) |
| `floors` | `cisco.catalystcenter` | 01 Site Hierarchy, 11 Reset | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/catalystcenter/content/module/floors/) |
| `sites_info` | `cisco.catalystcenter` | 01 Site Hierarchy, 02 Settings | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/catalystcenter/content/module/sites_info/) |
| `device_credential_workflow_manager` | `cisco.dnac` | 03 Credentials | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/device_credential_workflow_manager/) |
| `global_credential_info` | `cisco.dnac` | 03 Credentials | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/global_credential_info/) |
| `global_credential_delete` | `cisco.dnac` | 03 Credentials, 11 Reset | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/global_credential_delete/) |
| `discovery_workflow_manager` | `cisco.dnac` | 04 Device Discovery | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/discovery_workflow_manager/) |
| `site_info` | `cisco.dnac` | 05 Assign to Site | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/site_info/) |
| `assign_device_to_site` | `cisco.dnac` | 05 Assign to Site | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/assign_device_to_site/) |
| `template_workflow_manager` | `cisco.dnac` | 06 Template GitOps | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/template_workflow_manager/) |
| `network_profile_switching_workflow_manager` | `cisco.dnac` | 07 Network Profile | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/network_profile_switching_workflow_manager/) |
| `ios_command` | `cisco.ios` | 10 Backup My Configs | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/ios/content/module/ios_command/) |
| `nxos_command` | `cisco.nxos` | 10 Backup My Configs | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/nxos/content/module/nxos_command/) |
| `inventory_workflow_manager` | `cisco.dnac` | 11 Reset | [docs](https://galaxy.ansible.com/ui/repo/published/cisco/dnac/content/module/inventory_workflow_manager/) |
| `ansible.builtin.uri` | Ansible Core | 02, 03, 06, 08, 09, 11 | [docs](https://docs.ansible.com/ansible/latest/collections/ansible/builtin/uri_module.html) |

### Collection Installation

```bash
# cisco.catalystcenter (used by playbooks 01, 02 and 11)
ansible-galaxy collection install cisco.catalystcenter:==2.1.3

# cisco.dnac (used by playbooks 03–07 and 11)
ansible-galaxy collection install cisco.dnac:==6.46.0
```

Or install all dependencies at once from this folder using the shared `requirements.yml` and `requirements.txt`:

```bash
ansible-galaxy collection install -r requirements.yml
pip install -r requirements.txt
```

> **Note:** `cisco.catalystcenter` and `cisco.dnac` are maintained as separate collections on Ansible Galaxy. Playbooks 01, 02 and 11 use `cisco.catalystcenter` (newer API structure, `catalyst_response` key, `nameHierarchy` attribute). Playbooks 03–07 and 11 use `cisco.dnac` (legacy key names but broader module coverage); 08 and 09 call the REST API directly with `ansible.builtin.uri`. Do not substitute one for the other — the response schemas differ.

---

## Input Data Sources

Stages 01–05 and 07–09, and the reset (11), read one JSON file in the target project's `Settings/` directory, through the `catc_common` role. Stage 06 reads the GitHub repository instead:

### `settings.json`

Used by: **01–05, 07–09, 11**

Defines the site hierarchy shape and all site-scoped configuration: network settings (DNS, NTP, SNMP, etc.), device credentials, credential-to-site assignments, device management IPs (`device_list`), and network profile bindings, including the Day-N templates to deploy and their targets (`network_profile.DayNTemplateNames`). One `project[]` entry per site. `settings_json_path` in `inventory.yml` points at it.

```
Projects/
└── BGP_EVPN/
    └── Settings/
        └── settings.json
```

### `devices.json`

Used by: **none**

No playbook reads `devices.json`, and the BGP_EVPN project has none: device IPs come from `device_list`, and Day-N deployment targets from `network_profile.DayNTemplateNames`, in `settings.json`.

### GitHub Repository

Used by: **06**

Jinja2 template files (`.j2`) and composite definitions (`.yml`) stored in a subfolder of the configured GitHub repository. Fetched at runtime via the GitHub REST API — no local clone required.

| Parameter | Value |
|-----------|-------|
| `git_repo` | `https://github.com/imanassypov/TECOPS-2599.git` |
| `git_branch` | `main` (default in `roles/template_gitops/defaults/main.yml`; override in `inventory.yml` or with `-e`) |
| `git_repo_subfolder` | `Projects/BGP_EVPN/DayNTemplates` |

> **Cisco Live London 2027 only:** playbook 06 points at the TECOPS-2599 development fork for this edition. Previous editions used `https://github.com/imanassypov/CatalystCenter-BGP-EVPN-VXLAN.git` with subfolder `BGP EVPN`.

---

## Compatibility Matrix

All playbooks in this suite are verified against the following versions:

| Cisco Catalyst Center | `cisco.dnac` Collection | `cisco.catalystcenter` Collection | Ansible |
|-----------------------|-------------------------|------------------------------------|---------|
| 2.3.7.6 | 6.46.0 | 2.1.3 | ≥ 2.15 |
| 2.3.7.9 | 6.46.0 | 2.1.3 | ≥ 2.15 |

> Playbook 07 requires CatC **2.3.7.9** minimum — the `network_profile_switching_workflow_manager` module is not supported on 2.3.7.6.

---

## Ordering and Dependencies

The playbooks must be executed in the order shown. Each playbook depends on resources produced by earlier stages.

```
01 Site Hierarchy
      │  Creates the site tree — most later playbooks require sites to exist
      ▼
02 Network Settings           03 Device Credentials
      │  (can run in either order — both depend only on 01)
      └──────────────┬─────────────────────┘
                     ▼
             04 Device Discovery
                   │  Requires global credentials from 03
                   ▼
             05 Assign to Site
                   │  Requires discovered devices from 04
                   ▼
             08 Provision Devices
                   │  Pushes site settings; creates SDA provisioning record required by 09
                   │
      ┌────────────┘
      │
      │   06 Template GitOps  ←  (independent; can run any time after repo is configured)
      │         │
      │         ▼
      │   07 Network Profile
      │         │  Requires sites (01) and templates (06)
      │         │
      └─────────┴────────────▶  09 Composite Deployment
                                     Requires: provisioned devices (08)
                                               templates in CatC (06)
                                               profile bound to sites (07)

10 Backup My Configs  ←  (independent; can run at any point against SSH-reachable devices)

11 Reset  ←  (DESTRUCTIVE; undoes 08 → 01 in one run; stage 09's pushes stay)
```

**Deletion runs in reverse order** — 08 → 07 → 06 → 05 → 04 → 03 → 02 → 01 — to respect parent-child and dependency constraints. Stage 09's template pushes are CLI on the devices and cannot be undone. `playbooks/11_reset.yml` does this in one run; see [docs/11-reset.md](docs/11-reset.md).
