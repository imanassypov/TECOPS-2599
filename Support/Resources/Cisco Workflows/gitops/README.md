# GitOps Model Editor and Dispatcher (Cisco Workflows)

Two Cisco Workflows that change the fabric's data models the GitOps way. The **GitOps
Model Editor** lets a network operator change a DEFN data model, for example the ports of
each leaf in `DEFN-CLIENT-PORTS.j2`, and proposes the change as a GitHub pull request. The
**GitOps Dispatcher** deploys merged changes at the time the operator chose, through the
Ansible stages on the Script Server.

This folder is the Cisco Workflows half of the
[GitOps Pipeline](../../README.md#gitops-pipeline). The Script Server half,
`gitops-run.sh`, is in [Ansible/gitops](../../Ansible/gitops/README.md); both folders have
the same name.

> **Status: built and checked offline, not yet run in a Cisco Workflows tenant.** The
> Python logic and the generated JSON pass 60 tests, including a check of every reference
> in the JSON and a run of every embedded script. See [Not yet tested](#not-yet-tested).

## Contents

- [What is here](#what-is-here)
- [How the pieces fit](#how-the-pieces-fit)
- [GitOps-ModelEditor](#gitops-modeleditor)
- [GitOps-ScheduleChange](#gitops-schedulechange)
- [GitOps-Dispatcher](#gitops-dispatcher)
- [Pull request labels](#pull-request-labels)
- [Set up and import](#set-up-and-import)
- [Add another data model](#add-another-data-model)
- [Change the workflows](#change-the-workflows)
- [Security](#security)
- [Limits](#limits)
- [Not yet tested](#not-yet-tested)
- [Run the tests](#run-the-tests)

## What is here

| File | Purpose |
|------|---------|
| [workflow-templates/GitOps-ModelEditor.json](workflow-templates/GitOps-ModelEditor.json) | Template: the editor workflow and its six sub-workflows, with placeholders for your GitHub target. |
| [workflow-templates/GitOps-Dispatcher.json](workflow-templates/GitOps-Dispatcher.json) | Template: the deployment workflow and its two sub-workflows, with placeholders for your GitHub and Script Server targets. |
| [workflow-templates/prepare_import.py](workflow-templates/prepare_import.py) | Fills in the IDs of your tenant's targets and account keys, and writes the files to import to `workflow-import/`. |
| `workflow-import/` | The files to import, with your tenant's IDs. Created by `prepare_import.py` and ignored by Git. |
| [scripts/gitops_models.py](scripts/gitops_models.py) | Reads, edits and checks DEFN data models. The editor's logic. |
| [scripts/gitops_schedule.py](scripts/gitops_schedule.py) | The schedule prompt's choices and checks. |
| [scripts/gitops_dispatch.py](scripts/gitops_dispatch.py) | Decides what to deploy and when, and which labels each pull request gets. |
| [scripts/build_workflows.py](scripts/build_workflows.py) | Generates the two templates from the three scripts above. |
| [tests/](tests/) | Unit tests, and checks of the generated JSON. |

The two templates are generated. Change the Python files, never the JSON; see
[Change the workflows](#change-the-workflows).

Each file is one self-contained export, like workflows 1.0-7.0 of this suite: the
sub-workflows travel inside it. They have no categories: an import creates or updates the
categories it lists, which a tenant refuses for its own categories, and a category the tenant
does not have fails the import too. Target and account
key IDs differ per tenant, so the templates hold placeholders for them, and
`prepare_import.py` fills them in with the IDs of your targets, found by name. The GitHub
target can be the suite's `GITHUB` target or one of your own. Import the files from
`workflow-import/`, never the templates.

## How the pieces fit

```text
Operator -> GitOps-ModelEditor -> GitHub: new branch, commit, pull request
                                     |
                                     |  a person reviews and merges into main
                                     v
            GitOps-Dispatcher (every 15 minutes) reads the merged pull requests,
            labels them and, when a change is due:
                                     |
                                     |  SSH through the Workflows Remote
                                     v
            Script Server: gitops-run.sh -> Ansible stage 06 (sync the changed DEFN file)
                                         -> Ansible stage 09 (deploy to the affected leaves)
                                         -> Catalyst Center pushes the configuration
```

Both workflows read the fabric's **model registry**,
[Projects/BGP_EVPN/gitops.yml](../../../../Projects/BGP_EVPN/gitops.yml). It lists the
data models the editor may change (file, `{% set %}` block, fields, allowed values and
checks) and what runs when a DEFN file of the fabric changes. It refers only to `DEFN-*.j2`
data files: FUNC and FABRIC templates (logic) and the composite definition are never edited
and never deployed by this pipeline.

## GitOps-ModelEditor

Run inputs:

| Input | Default | Meaning |
|-------|---------|---------|
| Repository | `imanassypov/TECOPS-2599` | GitHub repository, as `owner/name`. |
| Branch | `main` | The branch the model is read from. The pull request goes into this branch. |
| Model Path | `Projects/BGP_EVPN/DayNTemplates/DEFN-CLIENT-PORTS.j2` | The DEFN data model file. It must be a model in its fabric's `gitops.yml`. |

Every field of a Cisco Workflows prompt must be filled in; there is no optional field.
So the prompts offer `-` where a field does not apply, and a field is asked either with a
list or with a text box, never both.

What a run does:

1. Checks the inputs and reads `Projects/<fabric>/gitops.yml` from the branch. If the
   branch does not have it, the run stops and says so.
2. Reads the model and the files its dropdowns need. For client ports these are
   `DEFN-OVERLAY.j2` (the VLANs) and `DEFN-NAC.j2` (a secret value that must never be shown).
3. Shows the **Choose Change** prompt until you choose *review and submit* or *cancel*. The
   prompt shows a table of the current values and any pending changes, and asks:

   | Field | What to choose |
   |-------|----------------|
   | Action | *update selected*, *add new*, *remove selected*, *review and submit* or *cancel*. |
   | Records | The records to update or remove, for example `Leaf-01 · GigabitEthernet1/0/3 · vlan 101 · client-red-01 · access · portfast`. Choose `-` to add a record. |
   | Fields | The fields to change when you update, for example `vlan`. Choose `-` to add or remove. |
   | Parent | Where a new record goes, for example `Leaf-01.dcloud.cisco.com`. Choose `-` unless you add. |

   Then one prompt per field, titled **Set** and the field name, for example **Set vlan**.
   It explains the field and shows the current values, and asks in one of three ways:

   | Field | Asked with | Example |
   |-------|------------|---------|
   | Takes one value from a list | A single-choice **Choose** list | `mode` (`access`, `trunk`, …), `portfast` (`true`, `false`) |
   | Takes several values from a list | A multi-choice **Choose** list | `vlan` (VLANs from `DEFN-OVERLAY.j2`) |
   | Anything else | A **Value** text box | `description`, `port` |

   `-` keeps the current value on an update, and leaves an optional field empty when you add.

   On an update, a multi-choice list also offers `add <value>` and `remove <value>` entries,
   for example `add 201` and `remove 101` for the VLANs of a trunk:
   - tick plain values (`101`, `201`) to make them the whole new list of every chosen record;
   - tick `add …` and `remove …` entries to change each chosen record's own list. With two
     trunks chosen, `add 201` adds VLAN 201 to both and keeps their other VLANs.

   Mixing the two kinds is refused. A list change that leaves a trunk without VLANs, or an
   access port without exactly one, is refused too.

   Each change is checked at once: for example the interface name, the description
   characters, a VLAN that exists, and no two records for the same port. A change that
   fails a check is not applied, and the next Choose Change prompt says why.
4. Calls [GitOps-ScheduleChange](#gitops-schedulechange): when should the change go live?
5. Shows the **Review Change** prompt: the changes, the time, the affected devices and the
   difference in the file. *create pull request* goes on; *cancel* ends the run.
6. Creates the branch `gitops/<model>/<date>-<time>-<operator>` from the chosen branch,
   commits the file and opens a pull request into the chosen branch. The commit fails if
   someone changed the file on that branch since the editor read it; the run then stops
   and leaves the new branch, which you can delete. The run's output `Pull Request URL` is
   the new pull request.

Nothing is written to GitHub before step 6. Each prompt is a task assigned to the person
who started the run, and expires after 72 hours.

The pull request description lists the changes, the time, the devices and the difference,
and ends with a block that the Dispatcher reads:

```text
<!-- gitops
models: [bgp_evpn.client_ports]
implement_at: '2027-02-12T22:00:00Z'
timezone: Europe/London
requested_by: student@example.com
devices: [Leaf-01.dcloud.cisco.com]
-->
```

`implement_at` is `on-merge` or a UTC time. `devices` lists the leaves whose ports changed;
stage 09 deploys only to them. A model that cannot tell which devices a change affects
writes no `devices` line, and stage 09 then deploys to every target.

## GitOps-ScheduleChange

A reusable sub-workflow that asks when a change goes live. The editor calls it, and any
future editor can call it the same way.

| Input | Meaning |
|-------|---------|
| Assignee | Who answers the prompt, for example the calling workflow's `started_by`. |
| Context | Markdown shown above the question, for example what is changing. |

| Output | Meaning |
|--------|---------|
| Implement At | `on-merge`, or a UTC time such as `2027-02-12T22:00:00Z`. |
| Time Zone | The time zone the operator chose, for example `America/New_York`. |
| Display | The time in words, for example `Fri 12 Feb 2027 22:00 EST (03:00 UTC)`. |

The **Ask When** prompt asks one thing: *as soon as it is merged* or *at a date and time I
choose*. Only for the second, the **Ask Date and Time** prompt follows:

| Field | Choices |
|-------|---------|
| Date | Today and the next 14 days, shown as `2027-02-12 Fri`. Prompts list options in alphabetical order, so each date starts with the year, month and day. The list starts on the earliest "today" of the time zones below. |
| Time | `00:00` to `23:45`, in 15-minute steps. |
| Timezone | `UTC`, `US Eastern (EST/EDT)`, `US Central (CST/CDT)`, `US Pacific (PST/PDT)`, `UK (GMT/BST)`, `Central Europe (CET/CEST)`, `Singapore (SGT)`, `Japan (JST)`, `Australia Eastern (AEST/AEDT)`. Summer time follows the date. |

A time must be at least 30 minutes ahead and at most 14 days ahead; a local time that
does not exist on that day (clock change) is refused. A refused answer is asked again,
with the reason. To offer other time zones, change `TIMEZONES` in
[scripts/gitops_schedule.py](scripts/gitops_schedule.py) and build again.

## GitOps-Dispatcher

Run inputs:

| Input | Default | Meaning |
|-------|---------|---------|
| Repository | `imanassypov/TECOPS-2599` | GitHub repository, as `owner/name`. |
| Runner | `~/TECOPS-2599/Support/Resources/Ansible/gitops/gitops-run.sh` | Path of `gitops-run.sh` on the Script Server. |

Start it with a **schedule rule every 15 minutes**. Scheduled changes go live only when it
runs, and it reports finished deployments. A **webhook rule** on every push to `main` is
optional: it makes *as soon as it is merged* changes start within a minute or two instead
of up to 15 minutes. See [Set up and import](#set-up-and-import).

What a run does:

1. Lists the 100 most recently updated merged pull requests with GitHub GraphQL: number,
   merge time and labels.
2. Picks those merged in the last 2 days that have no `gitops-` label yet, and those
   labelled `gitops-pending` or `gitops-deploying`.
3. Reads each one's description and changed file paths, and the `gitops.yml` (from `main`)
   of each fabric they touch. A fabric without a `gitops.yml` is skipped.
4. If a deployment is running, asks the Script Server: `gitops-run.sh status <job>`.
5. Decides, then adds and removes labels and writes comments on the pull requests.
6. If a change is due and nothing is running, starts it:
   `gitops-run.sh start <job> --file DEFN-X.j2 ... (--host H ... | --all-hosts | --skip-deploy)`,
   and labels the pull requests `gitops-deploying`.

How it decides:

- **Which files:** only `DEFN-*.j2` files that the registry lists as a model or matches with
  a `deploy_rules` pattern. A pull request that changes only FUNC, FABRIC or composite files
  gets `gitops-none` and is not deployed.
- **When:** at `implement_at` from the gitops block. A pull request with no block (changed
  by hand) or with `on-merge` is due at once.
- **Which devices:** the `devices` of the gitops block. Every target of the composite when
  the block has no `devices` line, when there is no block, or when the model's pipeline
  has `deploy_scope: all`. No stage 09 when the pipeline has only stage 06, or when
  `devices` is empty.
- **Changes to the same file go together.** Stage 06 syncs the whole file from `main`,
  which already holds every merged change to it. So waiting pull requests that change the
  same file deploy together, at the latest of their times: a scheduled change never goes
  out early, and a later change to the same file waits for it.
- **Late changes are not deployed.** A pull request merged more than 60 minutes after its
  time, or still waiting more than 60 minutes after its time, gets `gitops-reschedule`.
- **One deployment at a time.** A due change waits for the next run while another runs.

## Pull request labels

The labels are the Dispatcher's only memory, so you can read and change them in GitHub.
GitHub creates each label the first time the Dispatcher uses it.

| Label | Meaning | What to do |
|-------|---------|------------|
| `gitops-pending` | Merged; waits for its time, or for a running deployment. | Nothing. |
| `gitops-deploying` | `gitops-run.sh` is running stage 06 and stage 09. | Wait. The next run reports the result. |
| `gitops-deployed` | Both stages succeeded. | Check the switch. |
| `gitops-failed` | A stage failed, or the deployment could not start. The comment shows the end of the log. | Fix the cause, then replace the label with `gitops-pending` to try again. For a scheduled change, also set a new time (below). |
| `gitops-reschedule` | Its time passed, or the gitops block is not valid. The comment says which. | Edit the pull request description: set `implement_at` in the gitops block to a new UTC time in the future, for example `'2027-02-13T22:00:00Z'`, or fix the block. Then replace the label with `gitops-pending`. |
| `gitops-none` | No registered DEFN data changed. | Nothing. Deploy a FUNC or FABRIC change by hand with stages 06 and 09. |

## Set up and import

You need:

- The fabric built once, with the Ansible stages 01-09 or the workflows 1.0-7.0. The
  deployment runs Ansible stages 06 and 09, which use the Catalyst Center project
  `projectName` (default `Building P0`) and `settings.json`, as in the
  [Ansible project](../../Ansible/README.md).
- The Workflows Remote on the Script Server, shown as **Connected**.
- The Script Server's repository copy and Ansible set up as described in
  [Ansible/gitops](../../Ansible/gitops/README.md#before-the-first-run).

Steps:

1. **GitHub token and target.** Create a GitHub token for this repository only, in your
   account settings (<https://github.com/settings/personal-access-tokens/new>), not the
   repository's Settings tab. A fine-grained token needs **Contents**, **Pull requests**
   and **Issues** (labels and comments) read and write; **Metadata** read is added for you.
   In Cisco Workflows (**Automation > Targets**):
   - create an **HTTP Bearer Authentication** account key, for example
     `github-tecops-2599-gitops`, holding the token;
   - use an **HTTP Endpoint** target for GitHub: HTTPS, host `api.github.com`, port 443, with
     that account key as its **Default Account Key**. The suite's `GITHUB` target works;
     otherwise create one with a name you choose.

   The workflows use the target's default account key. If workflows 1.0-7.0 use the same
   target, they get the new token too, and it reads only this repository and public ones.
2. **SSH key for the Script Server.** Create a key pair for Cisco Workflows on your laptop,
   for example `ssh-keygen -t ed25519 -f ~/.ssh/workflows_script_server`, and add the public
   key to `~/.ssh/authorized_keys` of user `dcloud` on the Script Server. Keep the private
   key out of the repository.
3. **Script Server target.** In Cisco Workflows create:
   - a **Terminal Key-Based Credentials** account key `script-server-dcloud`: user `dcloud`,
     the private key from step 2;
   - a **Unix/Linux Endpoint** target `TECOPS Script Server`: host `198.18.134.28`, port 22,
     Bash `/bin/bash`, default account key `script-server-dcloud`, on the Script Server's
     Remote.
4. **Fill in the IDs.** From this folder run:

   ```bash
   python3 workflow-templates/prepare_import.py --organization-id <your organization ID>
   ```

   The Workflows API accepts only a Meraki Dashboard API key, so the first run asks for one
   at a hidden prompt. It never saves the key and never changes the tenant: it only reads
   the GitHub target `GITHUB` and the Script Server target
   `TECOPS Script Server`, their default account keys and the Remote. It checks their
   types and that the GitHub target uses `https://api.github.com`, then writes both files
   to `workflow-import/` with the IDs filled in and the targets and keys named as in your
   tenant, replacing earlier copies. Git ignores that folder. If your targets have other
   names, add `--github-target "<name>"` or `--server-target "<name>"`.

   The IDs it found are not secret. It saves them in `workflow-import/tenant-ids.json`, so
   later runs (`python3 workflow-templates/prepare_import.py`) need no API key and no
   organization ID. Add `--refresh` to look them up again, for example after you change a
   target's default account key.

   To try the editor before the Script Server is set up (steps 2 and 3), add
   `--editor-only`: it needs only the GitHub target and writes only
   `GitOps-ModelEditor.json`.
5. **Import.** Choose **Automation > Workspace**, the **Workflows** tab, **Actions >
   Import Workflow**, the **Browse** tab, and import both files from `workflow-import/`.
6. **Schedule rule.** Under **Automation > Rules**, create a **Schedule Rule**, for example
   `GitOps Dispatcher every 15 minutes`: Timezone UTC, Start Time a few minutes from now,
   Number of runs per day `96`, Run Every 15 minutes, applied to `GitOps-Dispatcher` with
   its default inputs.
7. **Webhook rule (optional).** Under **Automation > Rules > Webhooks**, create a webhook
   (content type `application/json`) and keep its URL and API key. Create a **Webhook
   Rule** on it with the condition Request Body *matches wildcard* `*refs/heads/main*`,
   applied to `GitOps-Dispatcher`. In the repository's **Settings > Webhooks**, add the
   webhook URL with the URL-encoded API key as the `api_key` query parameter, content type
   `application/json`, push events only. Treat that whole URL as a secret.
8. **First runs.**
   - Run `GitOps-ModelEditor`, make a change and cancel at the review. Nothing is written
     to GitHub.
   - Before the first Dispatcher run, look at the pull requests merged in the last 2 days.
     The Dispatcher deploys those that changed DEFN files. Label any you do not want
     deployed `gitops-none`.
   - Run `GitOps-Dispatcher` by hand once and read its labels and comments.

## Add another data model

The editor is generic: a new model needs a registry entry, not a workflow change.

1. Add the model under `models:` in the fabric's `gitops.yml`. Each model names its file,
   its `{% set %}` block, a `shape`, a `pipeline` and its `fields`:

   | Setting | Values |
   |---------|--------|
   | `shape` | `device_records` (a list of records per device, like client ports), `records` (a list of records), `mapping_list` (a key with one list per key) or `scalar` (one value, field `value`). |
   | Field `type` | `string`, `int`, `bool`, `enum` (with `values`) or `choice` (with a `source`: a DEFN file and a `select` path; `multiple` and `join` for several values). |
   | Field options | `required`, `help`, `max_length`, `min` and `max` (for `int`), `secret`, `validators` (`interface`, `ios_description`). |
   | Model options | `key` (the field that names a record), `label`, `parent_label`, `devices_from_parent`, `derived` (blocks kept equal to the keys of this one), `validators` (`client_port_vlans`, `port_overlap`). |

   The client ports model in [gitops.yml](../../../../Projects/BGP_EVPN/gitops.yml) uses
   most of these. The test registry in
   [tests/test_gitops_models.py](tests/test_gitops_models.py) has one model of each shape,
   built on the real DEFN files.
2. Check the registry from the repository root:

   ```bash
   python3 "Support/Resources/Cisco Workflows/gitops/scripts/gitops_models.py" validate --registry Projects/BGP_EVPN/gitops.yml
   ```

3. Merge the registry change, then run the editor with **Model Path** set to the new file.

## Change the workflows

1. Change the Python files in `scripts/`. The workflow layout (activities, prompts,
   loops) is in `build_workflows.py`.
2. Build and test:

   ```bash
   python3 scripts/build_workflows.py
   python3 -m unittest discover -s tests
   ```

3. Run `workflow-templates/prepare_import.py` again and import the files from
   `workflow-import/`. The workflow and activity IDs come from their names, so the import
   replaces the existing workflows.

Do not change the workflows in the Workflow Editor: the next build overwrites them.

## Security

- Operator answers and GitHub data reach the Python code only as script arguments. They
  are never pasted into the code, so they cannot change it.
- The SSH command is built only from checked parts: the job ID, `DEFN-*.j2` file names and
  hostnames. They are quoted, and `gitops-run.sh` checks them again.
- The Dispatcher writes to GitHub only labels and comments on pull requests.
- The GitHub token and the SSH key stay in their account keys in Cisco Workflows. The
  files hold only `*****` in their place, and `prepare_import.py` refuses a file that holds
  anything else.
- Values the registry marks as secret, such as the NAC key in `DEFN-NAC.j2`, are never shown
  in prompts, differences or pull requests.

## Limits

- The Dispatcher looks at the 100 most recently updated merged pull requests, and at the
  first 100 files of each.
- A pull request merged without a label more than 2 days before the Dispatcher sees it is
  not deployed. To deploy it, label it `gitops-pending`.
- Stage 06 reads `main` when it starts. A pull request that changes the same file and is
  merged in the seconds between a start and that read goes out with it.
- A Cisco Workflows string variable holds up to 1 MB, and Linux passes up to about 128 KB in
  one script argument. That is why the Dispatcher asks GitHub GraphQL for only the fields
  it needs. An editing session for client ports is about 13 KB.

## If an import fails

Run, from this folder:

```bash
python3 workflow-templates/prepare_import.py --organization-id <your organization ID> --diagnose
```

It only reads from the tenant. It shows the import state of each GitOps workflow and, for
a failed one, the error the tenant recorded, lists every invalid activity with the reason,
and saves each workflow as the tenant stored it (`workflow-import/tenant-<name>.json`). It checks that the categories and variable
types the templates refer to exist in your tenant, lists your targets, account keys and workflows
(names and IDs) in `workflow-import/tenant-report.json`, and saves an export of one of your
existing workflows as `workflow-import/tenant-export-sample.json`, to compare with the
templates. Both files stay in `workflow-import/`, which Git ignores.

## Not yet tested

These need a Cisco Workflows tenant and are the next tests:

- Import of both files, and the target and account key references after `prepare_import.py`.
  (The SWIM export this design follows also carried a `remotemetas` entry for the Remote;
  these files do not.)
- The answer format of a multi-select dropdown, and a prompt inside a While loop.
- The size of the embedded scripts (66 KB and 85 KB) and an empty script argument.
- SSH through the Remote, from a schedule rule and from a webhook rule.
- A full run: immediate, scheduled, two changes to the same file, and a late merge.

## Run the tests

With Python 3.9 or newer and PyYAML, from this folder:

```bash
python3 -m unittest discover -s tests
python3 scripts/build_workflows.py --check
```

`--check` fails when the templates are older than the scripts.
