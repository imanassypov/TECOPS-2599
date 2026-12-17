# Run the Site Hierarchy Playbook

## Overview Video

[![Build Site Hierarchy](https://img.youtube.com/vi/e7lGFKs2i1w/0.jpg)](https://www.youtube.com/watch?v=e7lGFKs2i1w)
> 💡 Tip: Ctrl/Cmd + Click the thumbnail to open the video in a new tab.

In this section we inspect the playbook and its role, confirm the shared vault, run `playbooks/01_site_hierarchy.yml`, and verify the resulting hierarchy in the Catalyst Center UI.

> All commands run on the **Script Server** (`ssh root@198.18.133.28`) inside the activated `~/tecops-venv` from the orientation module.

## Step 1 — Inspect the Playbook

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
ls playbooks roles/site_hierarchy/tasks
```

```text
playbooks:
00_site_deploy.yml       06_sync_templates.yml
01_site_hierarchy.yml    07_network_profile.yml
02_network_settings.yml  08_provision_devices.yml
03_credentials.yml       09_deploy_composite_template.yml
04_device_discovery.yml  10_backup_configs.yml
05_assign_to_site.yml

roles/site_hierarchy/tasks:
create_or_update_site.yml  delete_site.yml  main.yml
```

`playbooks/01_site_hierarchy.yml` sets the Catalyst Center connection defaults and runs two roles: `catc_common` (loads and validates `settings.json`) and `site_hierarchy`. The role's `tasks/main.yml` holds the main logic and includes two task files:

* `roles/site_hierarchy/tasks/create_or_update_site.yml` — runs once per path to create or update an Area/Building/Floor.
* `roles/site_hierarchy/tasks/delete_site.yml` — runs once per path (in deepest-first order) when `state: deleted`.

Open the shared `inventory.yml` to confirm the data path:

```bash
grep 'settings_json_path:' inventory.yml
# Expect: settings_json_path: "../../../Projects/BGP_EVPN/Settings/settings.json"
```

The `catc_common` role resolves this relative path from `Support/Resources/Ansible`, so it points to `~/TECOPS-2599/Projects/BGP_EVPN/Settings/settings.json` — the shared source-of-truth file.

## Step 2 — Confirm the Shared Vault

The playbook reads `catc_username` / `catc_password` from the shared vault you created in [Lab Setup](../catc-catcenter-0-orientation/04-labsetup.md#encrypt-in-place-workflow). There is nothing to copy or encrypt here — just confirm it is in place:

```bash
head -1 group_vars/all/vault.yml
# Expect: $ANSIBLE_VAULT;1.1;AES256
```

## Step 3 — Dry Run (Optional)

Confirm the playbook can read its inputs and authenticate to Catalyst Center without making any changes:

```bash
ansible-playbook playbooks/01_site_hierarchy.yml --check -v
```

If `--check` produces a `PLAY RECAP` with `failed=0`, the connection, vault, and JSON parsing are all wired up correctly.

## Step 4 — Apply the Hierarchy

```bash
ansible-playbook playbooks/01_site_hierarchy.yml
```

A successful run looks like:

```text
PLAY [Build Catalyst Center Site Hierarchy] *********************************

TASK [catc_common : Load settings JSON] *************************************
ok: [catalyst_center]

TASK [site_hierarchy : Collect all unique hierarchy paths including intermediate nodes] ***
ok: [catalyst_center]

TASK [site_hierarchy : Phase A — Fetch all existing sites from Catalyst Center] ***
ok: [catalyst_center]

TASK [site_hierarchy : Phase B — Create/update sites ...] *******************
included: /root/TECOPS-2599/Support/Resources/Ansible/roles/site_hierarchy/tasks/create_or_update_site.yml for catalyst_center => (item=Global/NA)
included: /root/TECOPS-2599/Support/Resources/Ansible/roles/site_hierarchy/tasks/create_or_update_site.yml for catalyst_center => (item=Global/NA/HQ San Jose)
included: /root/TECOPS-2599/Support/Resources/Ansible/roles/site_hierarchy/tasks/create_or_update_site.yml for catalyst_center => (item=Global/NA/HQ San Jose/Floor 1)
...

PLAY RECAP ******************************************************************
catalyst_center  : ok=27   changed=8    unreachable=0    failed=0    skipped=3
```

> [!TIP]
> Re-run the same command immediately. The second run should report `changed=0` — that is idempotency.

## Step 5 — Verify the Hierarchy in Catalyst Center

1. In Chrome, navigate to [**Catalyst Center**](https://198.18.129.100). If an SSL warning is displayed, click **Proceed to `https://198.18.129.100` (unsafe)**.

   ![SSL Error](../../images/common/platform/catc-SSLERROR.png?raw=true)

2. Log in:
   * **username:** `admin`
   * **password:** `C1sco12345`

   ![Login](../../images/common/platform/catc-Login.png?raw=true)

3. Click the **&#8801;** icon to open the menu.

   ![Hamburger](../../images/common/platform/catc-Menu.png?raw=true)

4. Select **Design → Network Hierarchy**.

   ![Menu](../../images/common/platform/catc-Menu-Hierarchy.png?raw=true)

5. Expand the hierarchy on the left and confirm that the Area / Building / Floor entries from `settings.json` are present.

   ![Verify](../../images/ansible/hierarchy/catc-Hierarchy-Student-Verify.png?raw=true)

## Summary

You have used a single declarative file (`settings.json`) and one Ansible playbook to build the foundational Catalyst Center site hierarchy. No clicking through Design pages, no UI screenshots to follow, and the same playbook can be re-run any time `settings.json` changes — only the deltas will be applied.

> [**Next Module**](../catc-catcenter-2-settings/01-intro.md)

> [**Return to LAB Menu**](../README.md)
