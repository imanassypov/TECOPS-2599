# Resources — TECOPS-2599 Automation Suite

> **As-Built Documentation**
> **Authors:** Keith Baldwin — Solutions Engineer — Automation HyperSpecialist (kebaldwi@cisco.com), Igor Manassypov — Systems Engineer (imanassy@cisco.com)
> **Copyright © 2024–2026 Cisco Systems, Inc. All rights reserved.**

This directory is the root of all automation resources, reference implementations, lab infrastructure, and supporting documentation for project **TECOPS-2599**. It is structured to serve multiple operational personas — network engineers, DevOps practitioners, and automation architects — with purpose-built content for each tooling layer used in the project.

---

## Table of Contents

1. [Business Overview](#business-overview)
2. [Resource Summary](#resource-summary)
3. [Ansible](#ansible)
   - [What It Solves](#what-it-solves)
   - [Contents](#ansible-contents)
   - [When to Use](#when-to-use-ansible)
4. [Cisco Workflows](#cisco-workflows)
   - [What It Solves](#what-it-solves-1)
   - [Contents](#cisco-workflows-contents)
   - [When to Use](#when-to-use-cisco-workflows)
5. [Python](#python)
   - [What It Solves](#what-it-solves-2)
   - [Contents](#python-contents)
   - [When to Use](#when-to-use-python)
6. [CML](#cml)
   - [What It Solves](#what-it-solves-3)
   - [Contents](#cml-contents)
   - [When to Use](#when-to-use-cml)
7. [Docs](#docs)
8. [Tooling Comparison](#tooling-comparison)
9. [Recommended Learning Path](#recommended-learning-path)
10. [GitOps Pipeline](#gitops-pipeline)

---

## Business Overview

TECOPS-2599 addresses a common enterprise and public-sector challenge: deploying and managing a Catalyst Center–managed network fabric at scale, consistently and repeatably, without manual GUI interaction.

Organisations face several operational pressures:

- **Speed to service** — new sites and devices must be commissioned faster than manual processes allow
- **Configuration consistency** — every device must reflect the same intent, regardless of who executed the change or when
- **Auditability** — every change must be traceable, repeatable, and reviewable by operations, security, and compliance teams
- **Risk reduction** — deployments must be idempotent so re-running automation does not cause outages or duplicate objects
- **Skill portability** — teams already proficient in Ansible, Python, or Cisco-native workflows must each find a familiar entry point to the same automation objectives

This resource suite addresses all five pressures through three parallel tooling paths — Ansible, Cisco Workflows, and Python — backed by a shared Cisco Modeling Labs (CML) lab environment and a supporting documentation layer. All three tooling paths produce the same outcome in Catalyst Center, enabling teams to choose the approach that best fits their operational model and existing skill set.

---

## Resource Summary

| Folder | Tooling | Primary Audience | Deployment Method |
|--------|---------|-----------------|-------------------|
| [Ansible/](Ansible/) | Ansible + cisco.catalystcenter collection | Network DevOps, CI/CD pipeline teams | `ansible-playbook` CLI or AWX/AAP |
| [Cisco Workflows/](Cisco%20Workflows/) | Cisco SecureX / XDR Workflow Manager | Cisco platform operators, NOC teams | Catalyst Center Workflow Manager |
| [Python/](Python/) | Pure Python + REST | Developers, troubleshooters, API learners | Direct Python execution |
| [CML/](CML/) | Cisco Modeling Labs | Lab engineers, training leads | CML server import |
| [Docs/](Docs/) | Reference documentation | All personas | Reference only |
| [images/](images/) | Supporting diagrams | Documentation support | Reference only |

---

## Ansible

### What It Solves

The Ansible suite provides a fully declarative, idempotent automation path for the complete Catalyst Center device onboarding lifecycle. It is designed for teams that operate infrastructure-as-code pipelines using Ansible playbooks and want to integrate Catalyst Center provisioning into existing CI/CD workflows (AWX, Ansible Automation Platform, GitHub Actions).

Each playbook targets one well-scoped Catalyst Center capability. Playbooks can be run individually for scoped changes or chained in sequence for full-site commissioning. All playbooks reference a shared `settings.json` and `devices.json` source-of-truth, ensuring consistent intent across runs.

**Business outcomes enabled:**

- Commissioning a new site — hierarchy, settings, credentials, discovery, provisioning — in a single pipeline execution
- Enforcing configuration baseline on existing sites without manual GUI interaction
- Detecting and correcting configuration drift by re-running idempotent playbooks
- Integrating network provisioning into broader infrastructure-as-code pipelines alongside compute and cloud resources

### Ansible Contents

**Full documentation:** [Ansible/README.md](Ansible/README.md)

| # | Playbook | File | Catalyst Center Outcome |
|---|----------|------|------------------------|
| 01 | Site Hierarchy | `playbooks/01_site_hierarchy.yml` | Areas, Buildings, and Floors created in correct parent-before-child order |
| 02 | Network Settings | `playbooks/02_network_settings.yml` | DNS, NTP, Syslog, SNMP, AAA, and banner applied per site |
| 03 | Device Credentials | `playbooks/03_credentials.yml` | CLI, SNMP v2c R/W, and NETCONF global credentials created and assigned |
| 04 | Device Discovery | `playbooks/04_device_discovery.yml` | Devices discovered and added to inventory |
| 05 | Assign to Site | `playbooks/05_assign_to_site.yml` | Devices placed under their designated site in the hierarchy |
| 06 | Template GitOps | `playbooks/06_sync_templates.yml` | Jinja2 and composite templates synced from GitHub into a CatC template project |
| 07 | Network Profile | `playbooks/07_network_profile.yml` | Switching Network Profile created and assigned to sites with Day-N templates |
| 08 | Provision Devices | `playbooks/08_provision_devices.yml` | Devices provisioned to site via SDA; idempotent skip for already-provisioned devices |
| 09 | Composite Deployment | `playbooks/09_deploy_composite_template.yml` | Composite Day-N templates deployed to managed devices with async task verification |

The suite uses the `cisco.catalystcenter` and `cisco.dnac` Ansible collections. Playbook `06` additionally integrates with a GitHub repository as a template source, enabling GitOps-driven template synchronization.

The [gitops/](Ansible/gitops/README.md) folder holds `gitops-run.sh`, which runs stages 06 and 09 for one merged data-model change when the Cisco Workflows GitOps Dispatcher asks for it. See [GitOps Pipeline](#gitops-pipeline).

### When to Use Ansible

- Your team already uses Ansible for infrastructure automation
- You need to integrate Catalyst Center provisioning into an AWX or Ansible Automation Platform pipeline
- You require role-based access control and Ansible Vault for credential management
- You want native Ansible state management (`present`, `absent`, `merged`, `deleted`) for idempotent operations
- You are building CI/CD-triggered provisioning triggered from code commits or pipeline events

---

## Cisco Workflows

### What It Solves

The Cisco Workflows suite provides a GitOps-native automation path for the same Catalyst Center provisioning lifecycle, using Cisco SecureX / XDR Workflow Manager as the execution engine. This path is designed for teams working within the Cisco platform ecosystem who prefer a GUI-driven, low-code workflow approach with visual execution tracking, native Catalyst Center task integration, and built-in retry and error handling.

Workflows read all configuration intent directly from a GitHub repository, making GitHub the single source of truth for site topology, network settings, Jinja2 templates, and composite template definitions. Every run reflects the current state of the repository, enabling GitOps-driven drift detection and correction.

**Business outcomes enabled:**

- Platform-native provisioning without external tooling dependencies (no Ansible control node required)
- Real-time visual execution status per workflow step in the Cisco workflow platform
- GitOps-driven template management — templates in GitHub are automatically synchronized to Catalyst Center on each workflow run
- Composite template lifecycle management — YAML-defined composite structures are built and committed automatically
- Deterministic site profile and provisioning automation from a single shared settings file

### Cisco Workflows Contents

**Full documentation:** [Cisco Workflows/README.md](Cisco%20Workflows/README.md)

| # | Workflow | JSON File | Catalyst Center Outcome |
|---|----------|-----------|------------------------|
| 01 | Build Hierarchy | `GitOps-BuildHierarchy-v3.json` | Areas, Buildings, and Floors created from GitHub settings |
| 02 | Build Settings | `GitOps-BuildSettings-v3.json` | Network settings and credentials applied per site |
| 03 | Device Discovery | `GitOps-DeviceDiscovery-v3.json` | Discovery jobs executed and devices assigned to sites |
| 04 | Build Templates | `GitOps-BuildTemplates-v3.json` | Day-N Jinja2 templates synchronized from GitHub into Template Hub |
| 05 | Composite Templates | `GitOps-BuildCompositeTemplate-v3.json` | Composite template built, assembled, and committed |
| 06 | Network Profile | `GitOps-BuildNetworkProfile-v3.json` | Switching profile created and bound to sites with template IDs |
| 07 | Provisioning | `GitOps-Provisioning-v3.json` | Devices provisioned via SDA and composite template deployed |

Each workflow bundles its own subworkflows and GitHub utility functions inline in the JSON definition. Workflows are imported into Catalyst Center Workflow Manager directly from the JSON files.

The [gitops/](Cisco%20Workflows/gitops/README.md) folder adds two workflows for day-N changes: the **GitOps Model Editor**, which changes a DEFN data model through prompts and opens a pull request, and the **GitOps Dispatcher**, which deploys merged changes at the chosen time. See [GitOps Pipeline](#gitops-pipeline).

### When to Use Cisco Workflows

- Your team operates primarily within the Cisco platform and prefers native GUI-driven workflow orchestration
- You want visual step-by-step execution status without writing or running scripts
- Your GitHub repository is already the source of truth for network configuration and template content
- You need built-in Catalyst Center task polling and error branching without writing retry logic
- Your organization's change management requires an auditable, platform-native execution record

---

## Python

### What It Solves

The Python suite provides direct REST API reference implementations that expose the raw Catalyst Center HTTP operations behind every Ansible playbook and Cisco Workflow step. This path is designed for developers, automation engineers, and troubleshooters who need to understand, debug, or extend the underlying API behavior outside of any abstraction layer.

Each Python script corresponds to a numbered Ansible operation. Running a script directly against a Catalyst Center instance produces the same outcome as the corresponding Ansible playbook or Cisco Workflow step, making the scripts useful for:

- Understanding exactly which API calls each automation step makes
- Diagnosing issues when Ansible collection modules or workflow actions produce unexpected results
- Prototyping new automation behavior before encoding it in a playbook or workflow
- Building lightweight custom automation tools that call Catalyst Center REST APIs directly

**Business outcomes enabled:**

- Faster root-cause analysis when abstraction layers obscure API errors
- Rapid prototyping of new provisioning capabilities without full playbook development cycle
- Developer onboarding to the Catalyst Center API surface without reading full API documentation
- Reusable helper library (`common/helpers.py`) for authentication, task polling, and HTTP session management

### Python Contents

**Full documentation:** [Python/README.md](Python/README.md)

| # | Script | Purpose |
|---|--------|---------|
| 01 | `site_hierarchy.py` | Create Area, Building, and Floor site paths from settings data |
| 02 | `network_settings.py` | Build and apply per-site network settings payloads |
| 03 | `credentials.py` | Create missing CLI, SNMP, and NETCONF global credentials |
| 04 | `device_discovery.py` | Submit discovery jobs from device list entries |
| 05 | `assign_to_site.py` | Group devices by hierarchy path and assign to site UUIDs |
| 6.1 | `authenticate.py` | Obtain JWT token (`X-Auth-Token`) for subsequent API calls |
| 6.2 | `create_project.py` | Idempotent template-project lookup and creation |
| 6.3 | `create_member_template.py` | Create and commit a Jinja2 member template |
| 6.4 | `create_composite_template.py` | Create and commit a composite template from member list |
| 07 | `network_profile.py` | Build switching network profile payloads |
| 08 | `deploy_composite.py` | Deploy composite template to managed devices |
| — | `common/helpers.py` | Shared HTTP, auth, config-loading, and task-polling helpers |

All scripts are driven by the same environment variables (`CATC_HOST`, `CATC_USERNAME`, `CATC_PASSWORD`) and reference the same `settings.json` used by the Ansible and Cisco Workflow suites.

### When to Use Python

- You need to diagnose an API error not surfaced clearly by Ansible or a Cisco Workflow
- You are onboarding developers to the Catalyst Center REST API and need clear, annotated examples
- You want to prototype a new provisioning capability before committing it to a playbook or workflow
- You are building a custom integration that calls Catalyst Center APIs directly from application code

---

## CML

### What It Solves

The Cisco Modeling Labs (CML) resources provide a fully virtualized lab environment that replicates the target network topology used throughout the project. The lab enables safe testing of automation against simulated devices before production deployment.

The CML folder contains everything needed to stand up a representative EVPN campus fabric — topology definitions, startup configurations for all nodes, a topology normalization script for older CML versions, and a visualization diagram.

**Business outcomes enabled:**

- Zero-risk validation of all Ansible playbooks, Cisco Workflows, and Python scripts before touching production infrastructure
- Consistent lab baseline across the team — every engineer imports the same topology and starts from the same known state
- Rapid iteration on automation logic — topology can be reset and re-commissioned in minutes
- Training and demonstration capability — the same lab used for development doubles as a Cisco Live session environment

### CML Contents

**Full documentation:** [CML/README.md](CML/README.md)

| Resource | Path | Description |
|----------|------|-------------|
| EVPN Campus Topology v2 | `Topology/EVPN_Campus_v2.yaml` | Recommended topology for CML 2.9.1 and later |
| EVPN Campus Topology v2 Normalized | `Topology/EVPN_Campus_v2_normalized.yaml` | Pre-normalized topology for CML earlier than 2.9.1 |
| Enterprise Sandbox Topology v1 | `Topology/EN-Sandbox-Lab-v1.yaml` | Alternative enterprise network sandbox layout |
| Startup Configurations | `Startup Configs/` | Pre-staged IOS-XE startup configs for all nodes |
| Normalization Script | `Scripts/cml_normalize.py` | Python utility to normalize topology files for older CML versions |
| Topology Diagram | `../images/cml_v2_topology.png` | Visual diagram of the v2 EVPN campus topology |

The startup configurations provide the IP addressing baseline (`198.18.128.0/18` addressing range) and initial routing state so that automation targets are reachable from the control plane immediately on lab start without additional manual configuration.

### When to Use CML

- Validating automation changes in a safe environment before a production change window
- Recreating a consistent known-good state after a failed automation run for debugging
- Demonstrating the full provisioning lifecycle during training or Cisco Live sessions
- Onboarding new team members to the project topology and automation flows

---

## Docs

The `Docs/` folder contains reference documentation for the TECOPS-2599 session.

**Full documentation:** [Docs/README.md](Docs/README.md)

This folder is intended for standalone reference materials that support the automation suite but do not belong in any single tooling subfolder.

---

## Tooling Comparison

The three automation paths — Ansible, Cisco Workflows, and Python — all produce the same outcome in Catalyst Center. The table below summarizes the key operational differences to guide tooling selection.

| Dimension | Ansible | Cisco Workflows | Python |
|-----------|---------|----------------|--------|
| Execution model | CLI / AWX / AAP pipeline | Catalyst Center Workflow Manager GUI | Direct script execution |
| Primary audience | DevOps, pipeline engineers | Cisco platform operators, NOC | Developers, troubleshooters |
| Abstraction level | Collection modules (high) | Workflow steps with subworkflows (high) | Raw REST API (low) |
| Idempotency | Native via Ansible state model | Enforced via FORCE Update flag and ID checks | Manual, per-script logic |
| Source of truth | `settings.json` + `devices.json` files | GitHub repository (GitOps) | Environment variables + `settings.json` |
| CI/CD integration | Native (AWX, AAP, GitHub Actions) | GitHub trigger via webhook possible | Custom pipeline scripting required |
| Credential management | Ansible Vault, AWX credentials | SecureX / XDR credential store | Environment variables |
| Execution visibility | Ansible output / AWX job logs | Workflow Manager step-by-step visual | Console stdout |
| Best for | Pipeline-driven, repeatable fleet ops | Platform-native, GUI-auditable ops | API debugging, prototyping, learning |

---

## Recommended Learning Path

For teams new to this project the following sequence builds understanding progressively:

1. **Stand up the lab** — Import the CML topology, start all nodes, and confirm reachability using the startup configurations in [CML/](CML/).

2. **Explore the Python examples** — Run the Python scripts in order (`1.0` through `8.0`) against the CML environment to understand the raw API calls and the data structures each step requires. See [Python/README.md](Python/README.md).

3. **Run the Ansible suite** — Execute the Ansible playbooks in order (`01` through `09`, or `playbooks/00_site_deploy.yml`) against the same CML environment. Observe how the collection modules abstract the same API behavior seen in step 2. See [Ansible/README.md](Ansible/README.md).

4. **Import and run the Cisco Workflows** — Import the seven workflow JSON files into Catalyst Center Workflow Manager and execute them in order against the CML environment. Observe the GitOps pull and task-level execution status. See [Cisco Workflows/README.md](Cisco%20Workflows/README.md).

5. **Adapt to your environment** — Update `settings.json` (and `devices.json` for Ansible) with your production topology and credential references, then run the tooling path that matches your operational model.

6. **Change the network the GitOps way** — Once the fabric is built, follow the [GitOps Pipeline](#gitops-pipeline) tutorial to change switch ports through a pull request.

---

## GitOps Pipeline

> **Status: in development for Cisco Live London 2027.** Steps 1 and 2 are done on the
> reference repository. Steps marked 🚧 are written from the built workflows but have not
> yet been run end to end in a lab.

In this tutorial you change the network the GitOps way, without logging in to a switch.
You change a small data file (a *data model*) in GitHub through a form in Cisco Workflows,
and choose when the change should go live. A person reviews and merges the change, and
automation pushes it to the network at the chosen time. The first model you edit is the list
of switch ports. The same editor handles the other data models of the fabric once they are
listed in the model registry.

### How it works

| # | Stage | What happens | Tools |
|---|-------|--------------|-------|
| 1 | Edit | In the Cisco Workflows **GitOps Model Editor** you pick the records to change, for example switch ports. Then you set new values, add records or remove them. Each change is checked at once. | Cisco Workflows |
| 2 | Schedule | You choose when the change goes live: as soon as it is merged, or at a date and time you pick. | Cisco Workflows |
| 3 | Propose | The workflow saves your change on a new branch in GitHub and opens a pull request. The pull request shows the change and records the schedule and the switches it affects. | Cisco Workflows, GitHub |
| 4 | Review and merge | A person reviews the pull request and merges it into `main`. Nothing reaches the network before this. | GitHub |
| 5 | Deploy | Every 15 minutes the Cisco Workflows **GitOps Dispatcher** looks at the merged pull requests and labels them. When a change is due, it starts a script on the Script Server, which runs only the Ansible stages the change needs (06 and 09), only for the affected switches. Catalyst Center then pushes the configuration. | Cisco Workflows, Ansible, Catalyst Center |

### Words you will see

- **Data model:** a file that describes what the network should look like. The first one you edit is the list of switch ports in `DEFN-CLIENT-PORTS.j2`.
- **Model registry:** a file that lists the data models the editor can change, their fields and allowed values, and what must run when each one changes.
- **Branch:** a separate line of work in a Git repository. The network is built from the `main` branch.
- **Pull request (PR):** a request to merge one branch into another. It shows exactly what will change.
- **Merge:** accepting a pull request, so that its changes become part of `main`.
- **Ruleset:** GitHub settings that protect a branch, for example "changes to `main` must come through a pull request".
- **Label:** a tag on a pull request. The Dispatcher uses labels such as `gitops-pending` and `gitops-deployed` to show where each change is.
- **Account key:** a credential stored in Cisco Workflows, for example the GitHub token. Workflows use it without showing it.

### Before you start

- The lab is running and you can reach it. Addresses and credentials are in [DCLOUD.md](../Labs/DCLOUD.md#access-and-credentials).
- The fabric has been built once, with the Ansible stages 01–09 or the Cisco Workflows 1.0–7.0, so Catalyst Center already manages the switches.
- You have a GitHub account with admin rights on the repository you use.
- You can sign in to Cisco Workflows, and the Workflows Remote on the Script Server shows **Connected** ([how to check](Ansible/README.md#check-and-start-the-workflows-remote)).

### Step 1: Look at the data model

Open [DEFN-CLIENT-PORTS.j2](../../Projects/BGP_EVPN/DayNTemplates/DEFN-CLIENT-PORTS.j2). It holds data only:

- `DEFN_CLIENT_PORTS` lists each leaf switch by name, for example `Leaf-01.dcloud.cisco.com`, with one line per port below it.
- Each port line has five keys: `port` (the interface), `vlan`, `description`, `portfast` (`true` or `false`) and `mode` (`access`, `trunk`, `autoconf` or `ibns`).
- `DEFN_CLIENT_PORT_DEVICES` repeats the leaf names. Catalyst Center templates cannot loop over the names in `DEFN_CLIENT_PORTS`, so they use this list instead.

Two other templates use this file. [FUNC-CLIENT-PORTS.j2](../../Projects/BGP_EVPN/DayNTemplates/FUNC-CLIENT-PORTS.j2) turns one port line into IOS-XE commands, and [FABRIC-CLIENT-PORTS.j2](../../Projects/BGP_EVPN/DayNTemplates/FABRIC-CLIENT-PORTS.j2) applies them to each leaf. The VLANs you can choose are the ones defined in [DEFN-OVERLAY.j2](../../Projects/BGP_EVPN/DayNTemplates/DEFN-OVERLAY.j2). In this tutorial you change only the data, never the templates.

### Step 2: Protect the `main` branch

Do this once for each repository. After it, every change reaches `main` through a pull request. You need admin rights on the repository. The reference repository, `imanassypov/TECOPS-2599`, already has this ruleset.

1. Open the repository on GitHub and click **Settings**.
2. In the left sidebar, under "Code, planning, and automation", open **Rulesets** and click **Rulesets**.
3. Click **New ruleset ▾ → New branch ruleset**.
4. Enter the name `main-protection` and set **Enforcement status** to **Active**.
5. Leave the **Bypass list** empty, so that the rules apply to everyone, admins included.
6. Under **Target branches**, click **Add target → Include default branch**.
7. Under **Branch rules**, keep **Restrict deletions** and **Block force pushes** checked. Check **Require a pull request before merging** and set **Required approvals** to `0`. Leave all other rules off.
8. Click **Create**.

Why `0` approvals? GitHub does not let you approve your own pull request. If you work alone and require one approval, nobody can merge. In a team, require one or more.

To check the result, replace `OWNER/REPO` with your repository and run:

```bash
gh api repos/OWNER/REPO/rules/branches/main --jq '.[].type'
```

The output lists `deletion`, `non_fast_forward` and `pull_request`.

GitHub enforces rulesets on private repositories only on paid plans (GitHub Pro or higher). On a free account they work on public repositories.

### Step 3: 🚧 Create a GitHub token for Cisco Workflows

The workflows read the repository, create branches and pull requests, and label pull
requests. They need a token for that. You create it here and give it to Cisco Workflows in
Step 5.

1. Open <https://github.com/settings/personal-access-tokens/new>. (These are your account settings: click your picture at the top right, then **Settings > Developer settings > Personal access tokens > Fine-grained tokens > Generate new token**. The repository's **Settings** tab has no Developer settings.)
2. Give it a name, for example `cisco-workflows-gitops`, and an expiry date after your lab.
3. Under **Repository access**, choose **Only select repositories** and pick your repository.
4. Under **Permissions**, set **Contents**, **Issues** and **Pull requests** to **Read and write**. **Metadata** is set to read-only for you.
5. Click **Generate token** and copy it. GitHub shows it only once. Do not save it in the repository.

### Step 4: 🚧 Let Cisco Workflows log in to the Script Server

The Dispatcher starts the deployment over SSH, through the Workflows Remote. It logs in as
`dcloud` with its own key.

1. On your laptop, create a key pair: `ssh-keygen -t ed25519 -f ~/.ssh/workflows_script_server`.
2. Add the public key (`~/.ssh/workflows_script_server.pub`) to `~/.ssh/authorized_keys` of `dcloud` on the Script Server.
3. In Cisco Workflows, create a **Terminal Key-Based Credentials** account key named `script-server-dcloud`: user `dcloud`, and the private key `~/.ssh/workflows_script_server`.
4. Create a **Unix/Linux Endpoint** target named `TECOPS Script Server`: host `198.18.134.28`, port `22`, Bash `/bin/bash`, default account key `script-server-dcloud`, using the Script Server's Remote.
5. On the Script Server, check that the repository copy is on a clean `main`: `git -C ~/TECOPS-2599 status`.

### Step 5: 🚧 Import the GitOps workflows

The workflows are in [Cisco Workflows/gitops](Cisco%20Workflows/gitops/README.md).

1. In Cisco Workflows choose **Automation > Targets**. Create an **HTTP Bearer Authentication** account key, for example `github-tecops-2599-gitops`, and paste the token from Step 3 into it. Then open the GitHub target (an **HTTP Endpoint** for `api.github.com`, port 443, HTTPS; the `GITHUB` target of workflows 1.0–7.0, or a new one) and make that key its **Default Account Key**.
2. From the workflows folder, run `python3 workflow-templates/prepare_import.py --organization-id <your organization ID>`. The organization ID is in the footer of the Meraki Dashboard. Add `--github-target "<name>"` if your GitHub target is not called `GITHUB`. It asks for a Meraki Dashboard API key (the Workflows API accepts only that key; it is not saved), looks up the IDs of the GitHub and Script Server targets and their keys, and writes both files, ready to import, to `workflow-import/` in the workflows folder. Git ignores that folder. It also saves the IDs there, so later runs need no key.
3. Choose **Automation > Workspace**, the **Workflows** tab, **Actions > Import Workflow**, the **Browse** tab, and import `GitOps-ModelEditor.json` and `GitOps-Dispatcher.json` from `workflow-import/`.
4. Under **Automation > Rules**, create a **Schedule Rule** that runs `GitOps-Dispatcher` every 15 minutes: Number of runs per day `96`, Run Every 15 minutes, start time a few minutes from now.

Before the first Dispatcher run, look at the pull requests merged in the last two days. The
Dispatcher deploys those that changed DEFN files. Label any you do not want deployed
`gitops-none`.

### Step 6: 🚧 Change a port with the editor

You move port `GigabitEthernet1/0/3` of `Leaf-01` from VLAN 101 to VLAN 102.

1. Run `GitOps-ModelEditor`. Keep the two inputs as they are: Repository `imanassypov/TECOPS-2599` (or your fork) and Model Path `Projects/BGP_EVPN/DayNTemplates/DEFN-CLIENT-PORTS.j2`.
2. The **Choose Branch** prompt lists the repository's branches, with `main` first. Choose `main`. The editor reads the data model from this branch, and the pull request goes into it.
3. The **Choose Change** prompt shows the ports of each leaf. Choose:
   - **Action:** `update selected`
   - **Records:** `Leaf-01 · GigabitEthernet1/0/3 · vlan 101 · client-red-01 · access · portfast`
   - **Fields:** `vlan`
   - **Parent:** `-` (every field must be filled in; `-` means it does not apply)
4. The **Set vlan** prompt shows the current value and lists the VLANs defined in `DEFN-OVERLAY.j2`. In **Choose**, pick `102`.
5. The Choose Change prompt comes back and lists your pending change. You can make more changes. When you are done, choose **Action:** `review and submit`, and `-` in Records, Fields and Parent.
6. The **Ask When** prompt asks when the change goes live. Choose `as soon as it is merged`.
7. The **Review Change** prompt shows the difference: one line of `DEFN-CLIENT-PORTS.j2` changes, and the device is `Leaf-01.dcloud.cisco.com`. Choose `create pull request`.

The run ends with the address of the new pull request. Nothing reaches the network yet.

### Step 7: 🚧 Review and merge the pull request

1. Open the pull request. Its description lists the change, when it goes live and the switch it affects. **Files changed** shows the one changed line.
2. At the end of the description is a `<!-- gitops ... -->` block. The Dispatcher reads it; leave it as it is.
3. Click **Merge pull request**. The ruleset from Step 2 allows the merge only through a pull request.

### Step 8: 🚧 Watch the deployment and check the switch

1. Within 15 minutes the Dispatcher labels the pull request `gitops-pending`, then `gitops-deploying`, and comments on it. A deployment takes a few minutes. When it ends, the next run labels it `gitops-deployed` (or `gitops-failed`, with the end of the log).
2. Log in to `Leaf-01` (address and credentials in [DCLOUD.md](../Labs/DCLOUD.md#access-and-credentials)) and run `show running-config interface GigabitEthernet1/0/3`. It shows `switchport access vlan 102`.
3. Try a scheduled change: run the editor again, move the port back to VLAN `101`, and in **Ask When** choose `at a date and time I choose`. The **Ask Date and Time** prompt follows: pick a time at least 30 minutes from now (times come in 15-minute steps). Merge before that time. The pull request stays `gitops-pending` until the time, and the port changes within 15 minutes after it.

### If something goes wrong

| What you see | What to do |
|--------------|------------|
| The editor ends with "... failed: ..." | The message says what is wrong, for example a model path that is not in the registry. Run the editor again. |
| A change is "Not applied" in the Choose Change prompt | The change broke a rule, for example a VLAN that does not exist. Choose again. |
| Label `gitops-failed` | Read the comment on the pull request. Fix the cause, then replace the label with `gitops-pending`. |
| Label `gitops-reschedule` | The time passed before the change could go live. Set a new time in the pull request's gitops block, then replace the label with `gitops-pending`. |
| Label `gitops-none` | The pull request changed no data model, for example only a FUNC or FABRIC template. Deploy such changes by hand with stages 06 and 09. |

More detail on each label is in the [workflows README](Cisco%20Workflows/gitops/README.md#pull-request-labels).

### Where the pieces live

| Piece | Location | Status |
|-------|----------|--------|
| Data model | [Projects/BGP_EVPN/DayNTemplates/DEFN-CLIENT-PORTS.j2](../../Projects/BGP_EVPN/DayNTemplates/DEFN-CLIENT-PORTS.j2) | Available |
| Model registry | [Projects/BGP_EVPN/gitops.yml](../../Projects/BGP_EVPN/gitops.yml) | Available |
| Model editor, scheduling sub-workflow and Dispatcher | [Cisco Workflows/gitops/](Cisco%20Workflows/gitops/README.md) | Built and tested offline; not yet imported into a tenant |
| Deployment script on the Script Server (`gitops-run.sh`) | [Ansible/gitops/](Ansible/gitops/README.md) | Built and tested locally; not yet run on the Script Server |
| Ansible stages the deployment runs | [06 Template GitOps](Ansible/docs/06-template-gitops.md), [09 Composite Deployment](Ansible/docs/09-composite-deployment.md) | Available |
