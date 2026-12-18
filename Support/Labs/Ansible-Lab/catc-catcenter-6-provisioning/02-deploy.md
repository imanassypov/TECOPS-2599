# Run the Provision and Composite Deploy Playbooks

## Overview Video

[![Device Provisioning pt 1](https://img.youtube.com/vi/S7bYW1pY90A/0.jpg)](https://www.youtube.com/watch?v=S7bYW1pY90A)
> 💡 Tip: Ctrl/Cmd + Click the thumbnail to open the video in a new tab.

[![Device Provisioning pt 2](https://img.youtube.com/vi/l3niI5GUvTs/0.jpg)](https://www.youtube.com/watch?v=l3niI5GUvTs)
> 💡 Tip: Ctrl/Cmd + Click the thumbnail to open the video in a new tab.

> All commands run on the Script Server (`ssh root@198.18.133.28`) with the `~/tecops-venv` activated.

## Part A — Provision Devices (08)

### Step 1 — Confirm the Shared Vault

Both playbooks in this module reuse the shared vault you created in [Lab Setup](../catc-catcenter-0-orientation/04-labsetup.md#encrypt-in-place-workflow). There is nothing to copy or encrypt — change to the Ansible folder and confirm the vault is in place:

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
head -1 group_vars/all/vault.yml
# Expect: $ANSIBLE_VAULT;1.1;AES256
```

### Step 2 — Run the Playbook

```bash
ansible-playbook playbooks/08_provision_devices.yml
```

The playbook authenticates once, then loops through each site that has a `device_list`, batching all of that site's devices into a single `POST /v1/sda/provisionDevices` call. Each call is async — the playbook polls `GET /v1/task/<taskId>` until completion before moving on.

> [!TIP]
> A site that already has every device provisioned will report `changed=false` for that batch. The playbook computes a set-difference between the requested IPs and the already-provisioned IPs before submitting; an empty difference skips the call entirely.

### Step 3 — Verify in Catalyst Center

1. Open Catalyst Center → **&#8801; Menu → Provision → Inventory**.

   ![Provision Inventory](../../images/ansible/provisioning/provision.png?raw=true)

2. Confirm each device's **Provisioning Status** column is green / *Success*.

   ![Provision Detail](../../images/ansible/provisioning/provision-detail.png?raw=true)

## Part B — Composite Template Deploy (09)

### Step 4 — Reuse the Shared Vault

No vault step is needed. `09_deploy_composite_template.yml` reads the same `group_vars/all/vault.yml` as Part A — stay in `~/TECOPS-2599/Support/Resources/Ansible`.

### Step 5 — Run the Playbook

```bash
ansible-playbook playbooks/09_deploy_composite_template.yml
```

For each `DayNTemplateNames` entry with `DeployTemplate: true`, the playbook:

1. Resolves the latest version UUID of the composite template.
2. Resolves the UUID of every target device IP.
3. Builds the `memberTemplateDeploymentInfo` payload (parameters per child template).
4. Submits the deploy via `POST /v2/template-programmer/template/deploy`.
5. Polls the task and surfaces `progress.failureReason` if any member fails to push.

A successful run reports `changed=true` per deploy entry. Re-running redeploys (template deploy has no built-in idempotency in CatC — repeat applies the same intent again, which is safe but is *not* a no-op).

### Step 6 — Verify on the Device

SSH directly to one of the target switches and inspect the running-config (or use the CatC UI's **Command Runner** if you prefer):

```bash
ssh netadmin@198.18.10.2
# C1sco12345
show running-config | section vrf
show running-config | section bgp
show running-config | section nve
```

You should see the BGP EVPN VRF, BGP, and NVE blocks rendered from the composite. The Catalyst Center UI also records the deploy in **Tools → Template Editor → Deployments** with one row per device target.

   ![Composite Deploy](../../images/ansible/composite/composite.png?raw=true)

   ![Provision Show](../../images/ansible/provisioning/provision-show.png?raw=true)

## Summary

You have walked the entire lifecycle of a Catalyst Center managed network through Ansible:

* **Hierarchy** built from `settings.json`.
* **Settings & credentials** applied per site.
* **Devices** discovered, authenticated, and placed at their sites.
* **Templates** synced from GitHub into a CatC Template Project.
* **Network Profile** built and bound to the sites.
* **Devices** provisioned and the composite Day-N template deployed.

Every step is repeatable, idempotent, and captured in version control. Re-running the seven modules against an empty Catalyst Center reproduces the entire fabric state from `settings.json` alone. To replay stages 01–09 in a single run, use `ansible-playbook playbooks/00_site_deploy.yml` from `~/TECOPS-2599/Support/Resources/Ansible`.

> [**Return to LAB Menu**](../README.md)
