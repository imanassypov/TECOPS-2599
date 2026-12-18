# Run the Template GitHub Sync Playbook

## Overview Video

[![Import Templates](https://img.youtube.com/vi/WcByI5TBV2Q/0.jpg)](https://www.youtube.com/watch?v=WcByI5TBV2Q)
> 💡 Tip: Ctrl/Cmd + Click the thumbnail to open the video in a new tab.

> All commands run on the Script Server (`ssh root@198.18.133.28`) with the `~/tecops-venv` activated.

## Step 1 — Inspect the Playbook and Role

```bash
cd ~/TECOPS-2599/Support/Resources/Ansible
ls playbooks/06_sync_templates.yml roles/template_gitops/defaults roles/template_gitops/tasks
```

```text
playbooks/06_sync_templates.yml

roles/template_gitops/defaults:
main.yml

roles/template_gitops/tasks:
main.yml  process_composite.yml  process_template.yml
```

`playbooks/06_sync_templates.yml` sets the `cisco.dnac` connection defaults and runs the `template_gitops` role. The role's `tasks/main.yml` holds the main logic and includes two task files:

* `process_template.yml` — runs once per simple `.j2` template (sync to CatC).
* `process_composite.yml` — runs once per `.yml` composite definition (resolve members, sync as one composite template).

## Step 2 — Confirm the Role Defaults

```bash
grep -E '^(git_|projectName)' roles/template_gitops/defaults/main.yml
```

For this lab the values should be:

```yaml
git_repo: "https://github.com/imanassypov/TECOPS-2599.git"
git_branch: "main"
git_repo_subfolder: "Projects/BGP_EVPN/DayNTemplates"
projectName: "Building P0"
```

To use different values, override them in the shared `inventory.yml` or with `-e`.

## Step 3 — Confirm the Shared Vault

The playbook reuses the shared vault you created in [Lab Setup](../catc-catcenter-0-orientation/04-labsetup.md#encrypt-in-place-workflow). There is nothing to copy or encrypt:

```bash
head -1 group_vars/all/vault.yml
# Expect: $ANSIBLE_VAULT;1.1;AES256
```

Optional: to raise GitHub's anonymous rate limit (60/hr → 5,000/hr), add `git_token: your_github_pat_here` with `ansible-vault edit group_vars/all/vault.yml`.

For the public repository in `git_repo`, anonymous access is sufficient — no `git_token` is required.

## Step 4 — Run the Playbook

```bash
ansible-playbook playbooks/06_sync_templates.yml
```

This stage follows the shared `catc_debug: false` setting from `inventory.yml`. Add `-e catc_debug=true` if you want the verbose SDK output.

Expect roughly the following stages in the console:

| Stage | Console hint |
|-------|--------------|
| GitHub repo / branch validation | `Validate repository access` / `Validate branch` |
| Tree listing | `Fetch repository tree` |
| Per-template fetch | `Fetch raw template ...` (one task per `.j2`) |
| Per-composite fetch | `Read composite definition ...` (one task per `.yml`) |
| Topological ordering | `Build template processing order` |
| CatC sync — flat templates | `process_template.yml` include — one *changed* per new/updated template |
| CatC sync — composites | `process_composite.yml` include — one *changed* per composite |

A successful first run produces `changed > 0` (every template is being created). Re-running with no source changes returns `changed=0`.

## Step 5 — Verify in Catalyst Center

1. Open Catalyst Center → **&#8801; Menu → Tools → Template Editor**.

   ![Template Editor](../../images/ansible/templates/templates.png?raw=true)

2. Expand the project named by `projectName` (see Step 2, or your override). You should see:

    - One entry per `.j2` file under `Projects/BGP_EVPN/DayNTemplates` in the repo.
    - One **composite** template per `.yml` file (notably `BGP-EVPN-BUILD`).

3. Open one of the templates (e.g. `FABRIC-VRF`). The body should match the `.j2` source, and the description field should contain the latest commit message and author.

4. Open the composite template (`BGP-EVPN-BUILD`). The **Properties** tab lists the member templates in the same order as the `.yml` definition.

## Summary

You have a fully populated Catalyst Center Template Project that mirrors a GitHub folder. Editing a `.j2` file in GitHub and re-running the playbook updates the corresponding template in CatC; adding a new file syncs it; removing a file leaves it in CatC (the playbook is `state: merged`-only — it does not delete templates).

> [**Next Module**](../catc-catcenter-5-networkprofiles/01-intro.md)

> [**Return to LAB Menu**](../README.md)
