#!/usr/bin/env python3
"""GitOps Dispatcher logic: decide what to deploy, and when, from merged pull requests.

Runs in the Python activities of the Cisco Workflows "GitOps-Dispatcher" workflow
(with gitops_models.py in the same script). The Dispatcher runs every 15 minutes
(schedule rule) and, optionally, on every push to main (webhook rule); each run
looks at the recently merged pull requests and moves each one through these labels:

  (new merge) -> gitops-pending -> gitops-deploying -> gitops-deployed
                                                    -> gitops-failed
  gitops-none        the pull request changed no registered DEFN data
  gitops-reschedule  its scheduled time passed before it could run, or its
                     gitops block is not valid

The labels are the only state, so every run makes the same decision. A pull
request deploys at the time in its <!-- gitops --> block, or as soon as it is
merged. Pending pull requests that change the same files deploy together, at
the latest of their times, so a scheduled change never goes out early. One
deployment runs at a time; it runs stage 06 for the changed DEFN files and
stage 09 for the affected devices through gitops-run.sh on the Script Server.
FUNC and FABRIC templates (logic) are never deployed.
"""
from __future__ import annotations

import datetime
import json
import re
import shlex
import sys

try:
    import gitops_models as gm
except ImportError:  # in Cisco Workflows both files are one script
    gm = sys.modules[__name__]

LABELS = {
    "pending": "gitops-pending",
    "deploying": "gitops-deploying",
    "deployed": "gitops-deployed",
    "failed": "gitops-failed",
    "reschedule": "gitops-reschedule",
    "none": "gitops-none",
}
STATE_LABELS = set(LABELS.values())
# Merged pull requests without a label are looked at for this long. Keep it short:
# when the Dispatcher is first turned on, older merges are not deployed.
LOOKBACK = datetime.timedelta(days=2)
GRACE = datetime.timedelta(minutes=60)
_RUNNER_RE = re.compile(r"[A-Za-z0-9_./~-]{1,200}")
_JOB_RE = re.compile(r"pr(?:-\d{1,7}){1,8}")
_DEFN_NAME_RE = re.compile(r"DEFN-[A-Za-z0-9._-]{1,100}\.j2")


class DispatchError(ValueError):
    """Input the Dispatcher cannot work with."""


def _time(text):
    return datetime.datetime.strptime(text.replace("Z", "+00:00")[:25], "%Y-%m-%dT%H:%M:%S%z")


def _stamp(when):
    return when.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _labels(pr):
    return {label.get("name") for label in pr.get("labels") or [] if isinstance(label, dict)}


def _state(pr):
    found = _labels(pr) & STATE_LABELS
    return next((k for k, v in LABELS.items() if v in found), None)


# The GitHub GraphQL queries the Dispatcher sends (POST /graphql). They ask only for
# the fields it needs, so the replies stay small enough to hand to the Python steps
# as script arguments (Linux allows about 128 KB per argument).
LIST_QUERY = ("query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { "
              "pullRequests(states: MERGED, first: 100, orderBy: {field: UPDATED_AT, direction: DESC}) { "
              "nodes { number mergedAt labels(first: 20) { nodes { name } } } } } }")
PR_QUERY = ("query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) { "
            "pullRequest(number: $number) { number body files(first: 100) { nodes { path } } } } }")


def _graphql(text):
    """The repository object of a GraphQL reply, or DispatchError with GitHub's message."""
    data = _loads(text, {})
    if not isinstance(data, dict):
        raise DispatchError("GitHub GraphQL reply is not a JSON object")
    if data.get("errors") or not isinstance(data.get("data"), dict):
        messages = "; ".join(str(e.get("message")) for e in data.get("errors") or [] if isinstance(e, dict))
        raise DispatchError("GitHub GraphQL query failed" + (f": {messages}" if messages else ""))
    repository = data["data"].get("repository")
    if not isinstance(repository, dict):
        raise DispatchError("GitHub GraphQL: the repository was not found, or the token cannot read it")
    return repository


def _nodes(obj, key):
    value = (obj or {}).get(key) or {}
    return [n for n in value.get("nodes") or [] if isinstance(n, dict)]


def prs_from_graphql(text):
    """LIST_QUERY reply -> [{number, merged_at, labels: [{name}], body: ""}]."""
    return [{"number": n.get("number"), "merged_at": n.get("mergedAt"),
             "labels": [{"name": label.get("name")} for label in _nodes(n, "labels")], "body": ""}
            for n in _nodes(_graphql(text), "pullRequests")]


def pr_from_graphql(text):
    """PR_QUERY reply -> {body, files: [path]}."""
    pr = _graphql(text).get("pullRequest") or {}
    return {"body": pr.get("body") or "",
            "files": [f["path"] for f in _nodes(pr, "files") if isinstance(f.get("path"), str)]}


def merged_prs(prs):
    """The merged pull requests of a list from prs_from_graphql()."""
    if not isinstance(prs, list):
        raise DispatchError("the pull request list is not a JSON list")
    return [pr for pr in prs if isinstance(pr, dict) and pr.get("merged_at") and isinstance(pr.get("number"), int)]


def scan(prs, now):
    """Numbers of the pull requests whose changed files the Dispatcher needs."""
    wanted = []
    for pr in merged_prs(prs):
        state = _state(pr)
        if state in ("pending", "deploying") or (state is None and _time(pr["merged_at"]) >= now - LOOKBACK):
            wanted.append(pr["number"])
    return wanted


def registry_paths(files_by_pr):
    paths = []
    for files in files_by_pr.values():
        for path in files:
            try:
                reg = gm.registry_path_for(path)
            except gm.ModelError:
                continue
            if reg not in paths:
                paths.append(reg)
    return paths


def running_job(prs):
    numbers = sorted(pr["number"] for pr in merged_prs(prs) if _state(pr) == "deploying")
    return job_id(numbers) if numbers else ""


def job_id(numbers):
    return "pr-" + "-".join(str(n) for n in sorted(numbers)[:8])


def _units(files, registries):
    """{(registry path, unit id, pipeline): [file]} for the DEFN files a pull request changed.

    Only files whose name is a plain DEFN-*.j2 name count: the names go into a
    command line on the Script Server.
    """
    units = {}
    for path in files:
        if not _DEFN_NAME_RE.fullmatch(path.rsplit("/", 1)[-1]):
            continue
        try:
            reg_path = gm.registry_path_for(path)
        except gm.ModelError:
            continue
        registry = registries.get(reg_path)
        unit = registry.unit_for_path(path) if registry else None
        if unit:
            units.setdefault((reg_path, unit[0], unit[1]), []).append(path)
    return units


def _post(repo, path, body):
    return json.dumps({"method": "POST", "path": f"/repos/{repo}{path}", "body": json.dumps(body)})


def _delete(repo, path):
    return json.dumps({"method": "DELETE", "path": f"/repos/{repo}{path}", "body": ""})


def _relabel(repo, number, old, new):
    actions = [_post(repo, f"/issues/{number}/labels", {"labels": [new]})]
    if old:
        actions.insert(0, _delete(repo, f"/issues/{number}/labels/{old}"))
    return actions


def _comment(repo, number, text):
    return _post(repo, f"/issues/{number}/comments", {"body": text})


def decide(repo, prs, files_by_pr, registries, status, runner, now):
    """Everything this run should do. Returns (actions, start command, pull requests it starts)."""
    _check_inputs(repo, runner)
    merged = {pr["number"]: pr for pr in merged_prs(prs)}
    actions, pending = [], []

    # 1. A running deployment: report it when it has finished. Only one runs at a time.
    deploying = sorted(n for n, pr in merged.items() if _state(pr) == "deploying")
    busy = False
    if deploying:
        result = (status or {}).get("state")
        if result in ("succeeded", "failed") or (status or {}).get("action") == "error":
            ok = result == "succeeded"
            tail = (status or {}).get("log_tail") or (status or {}).get("message") or ""
            for number in deploying:
                actions += _relabel(repo, number, LABELS["deploying"], LABELS["deployed" if ok else "failed"])
                text = (f"Deployed by the GitOps pipeline (job `{status.get('job', job_id(deploying))}`)."
                        if ok else "The GitOps deployment failed. End of the log:\n\n```\n" + tail[-1500:] + "\n```")
                actions.append(_comment(repo, number, text))
        else:
            busy = True

    # 2. New merges: decide whether they deploy, and when.
    for number, pr in merged.items():
        state = _state(pr)
        if state not in (None, "pending") or number not in files_by_pr:
            continue
        units = _units(files_by_pr[number], registries)
        pipes = [registries[reg].pipelines[pipe] for (reg, _, pipe) in units]
        if not any(pipe["stages"] for pipe in pipes):
            if state is None:
                actions += _relabel(repo, number, None, LABELS["none"])
            continue
        try:
            block = gm.parse_gitops_block(pr.get("body") or "")
        except gm.ModelError as exc:
            if state is None:
                actions += _relabel(repo, number, None, LABELS["reschedule"])
                actions.append(_comment(repo, number, f"Not deployed: {exc}. Fix the gitops block in the "
                                                      f"description, then replace the label with {LABELS['pending']}."))
            continue
        merged_at = _time(pr["merged_at"])
        at = merged_at if not block or block["implement_at"] == "on-merge" else _time(block["implement_at"])
        if block and block["implement_at"] != "on-merge" and at < merged_at - GRACE:
            if state is None:
                actions += _relabel(repo, number, None, LABELS["reschedule"])
                actions.append(_comment(repo, number, f"Not deployed: merged after its scheduled time {_stamp(at)}. "
                                                      "Choose a new time in the gitops block of the description, "
                                                      f"then replace the label with {LABELS['pending']}."))
            continue
        files = sorted({f for (reg, _, pipe), paths in units.items() if registries[reg].pipelines[pipe]["stages"]
                        for f in paths})
        # [] = sync only (no stage 09), None = every target, else the editor's device list.
        deploying_pipes = [pipe for pipe in pipes if "09" in pipe["stages"]]
        if not deploying_pipes:
            devices = []
        elif any(pipe["deploy_scope"] == "all" for pipe in deploying_pipes) or not block:
            devices = None
        else:
            devices = block["devices"]
        scheduled = bool(block) and block["implement_at"] != "on-merge"
        pending.append({"number": number, "at": at, "files": files, "devices": devices, "scheduled": scheduled})
        if state is None:
            actions += _relabel(repo, number, None, LABELS["pending"])
            when = f"at {_stamp(at)}" if at > now else "as soon as possible"
            actions.append(_comment(repo, number, f"The GitOps pipeline will deploy {', '.join(files)} {when}."))

    # 3. Group pending pull requests that share files; a group waits for its latest time.
    groups = []
    for item in sorted(pending, key=lambda p: p["number"]):
        joined = [g for g in groups if set(item["files"]) & {f for p in g for f in p["files"]}]
        merged_group = [item] + [p for g in joined for p in g]
        groups = [g for g in groups if g not in joined] + [merged_group]
    start, start_prs = "", []
    for group in sorted(groups, key=lambda g: max(p["at"] for p in g)):
        due = max(p["at"] for p in group)
        if any(p["scheduled"] for p in group) and due < now - GRACE:
            for p in group:
                actions += _relabel(repo, p["number"], LABELS["pending"], LABELS["reschedule"])
                actions.append(_comment(repo, p["number"], f"Not deployed: its time {_stamp(due)} passed more than "
                                                           "an hour ago. Choose a new time, then replace the label "
                                                           f"with {LABELS['pending']}."))
            continue
        if busy or start or due > now:
            continue
        numbers = sorted(p["number"] for p in group)
        files = sorted({f.rsplit("/", 1)[-1] for p in group for f in p["files"]})
        parts = [runner, "start", job_id(numbers)] + [x for f in files for x in ("--file", f)]
        if any(p["devices"] is None for p in group):
            parts.append("--all-hosts")
        else:
            hosts = sorted({d for p in group for d in p["devices"]})
            parts += [x for h in hosts for x in ("--host", h)] if hosts else ["--skip-deploy"]
        # Every part is already checked against a strict pattern; quoting is a second guard.
        start, start_prs = " ".join(shlex.quote(p) if p != runner else p for p in parts), numbers
    return actions, start, start_prs


def started(repo, reply, numbers):
    """Labels and comments after gitops-run.sh start replied."""
    actions = []
    action = (reply or {}).get("action")
    for number in numbers:
        if action == "started":
            actions += _relabel(repo, number, LABELS["pending"], LABELS["deploying"])
            actions.append(_comment(repo, number, f"GitOps deployment started (job `{reply.get('job')}`)."))
        elif action != "busy":
            actions += _relabel(repo, number, LABELS["pending"], LABELS["failed"])
            actions.append(_comment(repo, number, "The GitOps deployment could not start: "
                                                  + str((reply or {}).get("message") or "no reply from the Script Server")))
    return actions


# --------------------------------------------------------------------------
# Cisco Workflows entry point
# --------------------------------------------------------------------------
# The "GitOps-DispatchStep" sub-workflow runs gitops_models.py and this file as
# one Python script and calls dispatch_step() with the script arguments. next_step tells the
# Dispatcher where to go: ok, status (ask the Script Server about a running job),
# decide, start, done or error.
DISPATCH_OUTPUTS = ("numbers", "paths", "value", "owner", "name", "job", "command", "actions", "start_command",
                    "start_prs", "method", "path", "body", "error", "next_step")


def _loads(text, default):
    text = (text or "").strip()
    if not text:
        return default
    return json.loads(text)


def _reply(text):
    """The JSON line gitops-run.sh printed, from SSH output that may hold other lines too."""
    for line in reversed((text or "").splitlines()):
        start = line.find("{")
        if start < 0:
            continue
        try:
            data = json.loads(line[start:])
        except ValueError:
            continue
        if isinstance(data, dict) and "action" in data:
            return data
    return None


def _check_inputs(repo, runner):
    if not gm._REPO_RE.fullmatch(repo or ""):
        raise DispatchError("Repository must look like owner/name")
    if not _RUNNER_RE.fullmatch(runner or "") or ".." in runner:
        raise DispatchError("Runner must be a path such as ~/TECOPS-2599/Support/Resources/Ansible/gitops/gitops-run.sh")


def dispatch_step(argv):
    """inputs | scan | collect_pr | registries | collect_registry | job | decide | started | action

    inputs   repository, runner -> owner, name, body (the LIST_QUERY request)
    scan     LIST_QUERY reply -> value (pull requests), numbers (those to look at)
    collect_pr  details, number, PR_QUERY reply -> value (details with this pull request)
    """
    out = {name: "" for name in DISPATCH_OUTPUTS}
    for name in ("numbers", "paths", "actions", "start_prs"):
        out[name] = "[]"
    out["next_step"] = "ok"
    args = list(argv) + [""] * 10
    now = datetime.datetime.now(datetime.timezone.utc)
    try:
        command = args[0]
        if command == "inputs":
            repo = args[1].strip()
            _check_inputs(repo, args[2].strip())
            owner, name = repo.split("/")
            out.update(owner=owner, name=name,
                       body=json.dumps({"query": LIST_QUERY, "variables": {"owner": owner, "name": name}}))
        elif command == "scan":
            prs = prs_from_graphql(args[1])
            out.update(value=json.dumps(prs), numbers=json.dumps([str(n) for n in scan(prs, now)]))
        elif command == "collect_pr":
            details = _loads(args[1], {})
            details[str(int(args[2]))] = pr_from_graphql(args[3])
            out["value"] = json.dumps(details)
        elif command == "registries":
            details = _loads(args[1], {})
            out["paths"] = json.dumps(registry_paths({k: v["files"] for k, v in details.items()}))
        elif command == "collect_registry":
            # A fabric without a gitops.yml (HTTP 404) is skipped: its files are not deployed.
            registries = _loads(args[1], {})
            if args[3].strip() == "200":
                registries[args[2]] = gm._clean_b64(_loads(args[4], {}).get("content", ""))
            out["value"] = json.dumps(registries)
        elif command == "job":
            runner = args[2].strip()
            _check_inputs("a/b", runner)
            out["job"] = running_job(_loads(args[1], []))
            out["command"] = f"{runner} status {out['job']}" if out["job"] else ""
            out["next_step"] = "status" if out["job"] else "decide"
        elif command == "decide":
            repo, prs, details, regs, status, runner = args[1], _loads(args[2], []), _loads(args[3], {}), \
                _loads(args[4], {}), _reply(args[5]), args[6].strip()
            for pr in prs:
                pr["body"] = details.get(str(pr.get("number")), {}).get("body", "")
            registries = {}
            for path, data in regs.items():
                try:
                    registries[path] = gm.Registry(gm._unb64(data), path)
                except gm.ModelError:
                    continue  # a broken registry deploys nothing; the editor reports it
            files_by_pr = {int(k): v["files"] for k, v in details.items()}
            actions, start, numbers = decide(repo, prs, files_by_pr, registries, status, runner, now)
            out.update(actions=json.dumps(actions), start_command=start, start_prs=json.dumps(numbers),
                       next_step="start" if start else "done")
        elif command == "started":
            out["actions"] = json.dumps(started(args[1], _reply(args[2]), _loads(args[3], [])))
        elif command == "action":
            action = json.loads(args[1])
            if action.get("method") not in ("POST", "DELETE") or not str(action.get("path", "")).startswith("/repos/"):
                raise DispatchError("an action must be a POST or DELETE on /repos/")
            out.update(method=action["method"], path=action["path"], body=action.get("body", ""))
        else:
            raise DispatchError(f"unknown command {command!r}")
    except (DispatchError, gm.ModelError, ValueError, KeyError, TypeError, AttributeError) as exc:
        out["error"] = str(exc) or exc.__class__.__name__
        out["next_step"] = "error"
    return out
