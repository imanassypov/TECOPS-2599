# GitOps runner (`gitops-run.sh`)

This folder is the Script Server half of the [GitOps Pipeline](../../README.md#gitops-pipeline).
The Cisco Workflows **GitOps Dispatcher** decides which merged data-model changes to
deploy, when, and to which devices. It then calls `gitops-run.sh` over SSH, and the script
runs the Ansible stages. The Cisco Workflows half, with the model editor and the
Dispatcher, is in [Cisco Workflows/gitops](../../Cisco%20Workflows/gitops/README.md); both
folders have the same name.

> **Status: tested locally, not yet run on the Script Server or by the Dispatcher.** The
> tests use a stub `ansible-playbook` and throwaway Git repositories, so they never reach
> Catalyst Center.

## What is here

| File | Purpose |
|------|---------|
| [gitops-run.sh](gitops-run.sh) | Starts a deployment (stage 06, then stage 09) in the background, and reports its result. |
| [tests/test_gitops_run.py](tests/test_gitops_run.py) | Tests of `gitops-run.sh`. |

The script makes no decisions of its own: the schedule, the files and the devices all come
from the Dispatcher. It only checks its arguments, runs the stages and reports.

## Commands

```text
gitops-run.sh start <job> --file DEFN-X.j2 [--file ...] (--host H [--host ...] | --all-hosts | --skip-deploy)
gitops-run.sh status <job>
```

| Argument | Meaning |
|----------|---------|
| `<job>` | The job ID: `pr-` and the pull request numbers, for example `pr-12` or `pr-12-15`. |
| `--file` | A `DEFN-*.j2` file name, without its folder. Stage 06 syncs only these files. |
| `--host` | A device hostname. Stage 09 deploys only to these devices. |
| `--all-hosts` | Stage 09 deploys to every target of the composite templates. |
| `--skip-deploy` | Only stage 06 runs. |

**`start`** does these steps, then replies at once while the job runs in the background:

1. Checks every argument against a strict pattern.
2. Takes the lock. If another job runs, it replies `busy`. If the same job runs, it replies
   `started` again.
3. Checks that the repository copy is on `main` with no local changes, then fast-forwards
   it to `origin/main`.
4. Starts stage 06 (`06_sync_templates.yml`) for the files and, if it succeeds, stage 09
   (`09_deploy_composite_template.yml`) for the hosts. Starting a finished job again runs
   it again; its earlier files are kept with a time stamp.

**`status`** reports `running`, `succeeded` or `failed`, the exit code of each stage
(`rc06`, `rc09`; `skipped` when stage 09 did not run) and the last 30 lines of the log. A
job whose process has gone without a result (for example after a reboot) is reported
`failed`.

Every call prints one line of JSON and exits with 0 when it handled the request, refusals
included. For example:

```text
$ gitops-run.sh start pr-12 --file DEFN-CLIENT-PORTS.j2 --host Leaf-01.dcloud.cisco.com
{"action": "started", "message": "job pr-12 started", "job": "pr-12", "log": "/home/dcloud/.gitops-run/pr-12.log"}

$ gitops-run.sh status pr-12
{"state": "succeeded", "started": "...", "head": "<commit>", "files": "DEFN-CLIENT-PORTS.j2", "hosts": "Leaf-01.dcloud.cisco.com", "job": "pr-12", "rc06": "0", "rc09": "0", "finished": "...", "action": "status", "log_tail": "..."}

$ gitops-run.sh start pr-13 --file FABRIC-NVE.j2 --all-hosts
{"action": "error", "message": "--file must be a DEFN-*.j2 file name"}
```

| `action` | Meaning |
|----------|---------|
| `started` | The job started, or was already running. |
| `busy` | Another job is running. The Dispatcher tries again on its next run. |
| `status` | The reply to `status`. |
| `error` | The request was refused; `message` says why. Nothing ran. |

## What it keeps

Everything is in `~/.gitops-run/`, readable only by the user:

| File | Content |
|------|---------|
| `<job>.json` | The job's status, as `status` reports it. |
| `<job>.log` | The output of both stages. |
| `<job>.06.json`, `<job>.09.json` | The Ansible settings of the job (below). |
| `lock/` | Exists while a job runs. Holds the job's process ID and job ID. |

## Settings it passes to Ansible

| Stage | Setting | Value |
|-------|---------|-------|
| 06 | `template_gitops_only_files` | The `--file` names. Stage 06 syncs only these files. |
| 06 | `gitops_runner_job` | The job ID. It also lets the run past the scheduled-change check below. |
| 09 | `composite_deploy_limit_hostnames` | The `--host` names. Not set with `--all-hosts`. |

They are described in [docs/06](../docs/06-template-gitops.md#gitops-runner-settings) and
[docs/09](../docs/09-composite-deployment.md#role-defaults). With their defaults, the
stages behave as before.

## Manual runs while changes wait

A scheduled change is merged into `main` before its time. A manual stage 06 run would sync
it early, so stage 06 first asks GitHub for pull requests labelled `gitops-pending` or
`gitops-reschedule` (`gitops_hold_labels`) and stops if there are any. To run anyway:

```bash
ansible-playbook playbooks/06_sync_templates.yml -e gitops_ignore_pending=true
```

Runs started by `gitops-run.sh` set `gitops_runner_job` and are not stopped.

## Before the first run

On the Script Server, as user `dcloud`:

- The repository copy is `~/TECOPS-2599`, on `main`, with no local changes
  (`git -C ~/TECOPS-2599 status`). `git fetch` must work without a password prompt.
- `install-ansible.sh` has created `~/tecops-venv`, `~/.vault_pass` and the vault
  ([Ansible README](../README.md)).
- Cisco Workflows' SSH public key is in `~/.ssh/authorized_keys`
  ([setup step 2](../../Cisco%20Workflows/gitops/README.md#set-up-and-import)).

Check the path without starting anything:

```bash
~/TECOPS-2599/Support/Resources/Ansible/gitops/gitops-run.sh status pr-1
```

It replies `{"action": "error", "message": "job pr-1 not found", "job": "pr-1"}`. A `start`
runs the real stages against Catalyst Center.

## Design rules

- Only merged content is deployed: the copy must be a clean `main`, fast-forwarded to
  `origin/main`, and stage 06 reads the templates from GitHub `main`.
- Every argument is checked against a strict pattern; only `DEFN-*.j2` files are accepted.
  FUNC and FABRIC templates (logic) are never deployed this way.
- One job at a time. The lock is a folder (created in one step) holding the job's process ID;
  a lock whose process has gone is removed.
- The job runs detached from the SSH session (`setsid`), so it outlives the call.
- No secrets in this folder. The vault and `~/.vault_pass` stay where `install-ansible.sh`
  puts them.

For the tests, environment variables replace the default paths: `GITOPS_REPO` (repository
copy), `GITOPS_STATE` (`~/.gitops-run`), `GITOPS_VENV` (`~/tecops-venv`) and
`GITOPS_ANSIBLE_PLAYBOOK`.

## Run the tests

From the repository root, with Python 3 and Git:

```bash
python3 -m unittest discover -s Support/Resources/Ansible/gitops/tests
shellcheck Support/Resources/Ansible/gitops/gitops-run.sh
```
