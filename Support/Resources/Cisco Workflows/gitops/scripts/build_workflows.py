#!/usr/bin/env python3
"""Build the Cisco Workflows templates of the GitOps Model Editor and Dispatcher.

Writes two files to ../workflow-templates:

  GitOps-ModelEditor.json   the operator workflow and its sub-workflows
  GitOps-Dispatcher.json    the deployment workflow and its sub-workflows

They hold placeholders for the tenant's target and account key IDs;
workflow-templates/prepare_import.py fills them in and writes the files to import
into the Git-ignored workflow-import folder.

Each file is one Cisco Workflows export, like the other workflows of this suite:
the sub-workflows travel inside it. The Python activities carry the code of
scripts/gitops_models.py, gitops_schedule.py and gitops_dispatch.py, so change
those files, never the JSON, and build again:

    python3 scripts/build_workflows.py           # write the two files
    python3 scripts/build_workflows.py --check   # fail if they are out of date

Object IDs are derived from names, so a rebuild changes only what changed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FOLDER = HERE.parent
TEMPLATES = FOLDER / "workflow-templates"
sys.path.insert(0, str(HERE))
from gitops_dispatch import PR_QUERY  # noqa: E402
from gitops_schedule import WHEN_SCHEDULED  # noqa: E402
EDITOR_FILE = "GitOps-ModelEditor.json"
DISPATCHER_FILE = "GitOps-Dispatcher.json"

# Target and account key IDs differ per tenant, so the files hold placeholders;
# prepare_import.py finds the tenant's targets by name and fills in their IDs.
# The GitHub target is an HTTP Endpoint for api.github.com; its default account key
# (HTTP Bearer Authentication) holds the GitHub token.
GITHUB_TARGET = "REPLACE_WITH_GITHUB_TARGET_ID"
GITHUB_KEY = "REPLACE_WITH_GITHUB_ACCOUNT_KEY_ID"
# No categories: an import creates or updates the categories it lists, and a tenant
# refuses that for its own categories ("Category create/update errored: conflict",
# tenant 443964), while a category it does not have fails the import too.
# The Script Server target (Unix/Linux Endpoint) uses the tenant's Remote.
SERVER_TARGET = "REPLACE_WITH_SCRIPT_SERVER_TARGET_ID"
SERVER_KEY = "REPLACE_WITH_SCRIPT_SERVER_ACCOUNT_KEY_ID"
SERVER_REMOTE = "REPLACE_WITH_REMOTE_ID"
SERVER_NAME = "TECOPS Script Server"
SERVER_HOST = "198.18.134.28"
ARRAY_SCHEMA = "variable_type_array_01JhSTW61I3ZU2IfL7dwQox83eFDzE1qUiA"

DEFAULT_REPOSITORY = "imanassypov/TECOPS-2599"
DEFAULT_MODEL = "Projects/BGP_EVPN/DayNTemplates/DEFN-CLIENT-PORTS.j2"
DEFAULT_RUNNER = "~/TECOPS-2599/Support/Resources/Ansible/gitops/gitops-run.sh"
DEFAULT_TIMEZONE = "Europe/London"
GITHUB_HEADERS = [{"name": "Accept", "value": "application/vnd.github+json"},
                  {"name": "User-Agent", "value": "cisco-workflows"},
                  {"name": "X-GitHub-Api-Version", "value": "2022-11-28"}]

_UPPER = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_ALNUM = _UPPER + "abcdefghijklmnopqrstuvwxyz"


# A Cisco Workflows ID is 35 characters: a 64-bit number in base 36 (13 characters; it
# grows with the creation time) and a 128-bit number in base 62 (22 characters). All
# 7,390 real IDs checked (tenant 443964, the 1.0-7.0 suite, SWIM) fit that; the largest
# 128-bit number is 7n42DGM5Tflk9n8mt7Fhc7, which is why the 14th character is 0-7.
# The import refuses or replaces an ID that does not fit ("invalid workflow_unique_name",
# "not valid definition", or a new ID, which empties the activities that use the old one).
# These IDs use a time one day before an account key made on 2026-12-18
# (030R3DLJ2C0PJ...), plus a small offset per object, so a rebuild gives the same IDs.
ID_PATTERN = re.compile(r"0[0-3][0-9A-Z]{11}[0-7][0-9A-Za-z]{21}")
_ID_TIME = int("030R3DLJ2C0PJ", 36) - 8 * 86_400 * 10**9 // 36
_ID_SPREAD = 8 * 10**12 // 36


def _base36(number, width):
    digits = ""
    while number:
        number, rest = divmod(number, 36)
        digits = _UPPER[rest] + digits
    return digits.rjust(width, "0")


def _base62(number, width):
    digits = ""
    while number:
        number, rest = divmod(number, 62)
        digits = _ALNUM[rest] + digits
    return digits.rjust(width, "0")


def valid_id(uid):
    """True if uid (the 35 characters after the prefix) has the structure of a real ID."""
    if not ID_PATTERN.fullmatch(uid):
        return False
    tail = 0
    for char in uid[13:]:
        tail = tail * 62 + _ALNUM.index(char)
    return int(uid[:13], 36) < 2**64 and tail < 2**128


def make_id(key):
    """A 35-character object ID in the Cisco Workflows format, derived from key."""
    seed = hashlib.sha256(f"tecops-2599/gitops/{key}".encode()).digest()
    seed += hashlib.sha256(seed).digest()
    when = _ID_TIME + int.from_bytes(seed[:8], "big") % _ID_SPREAD
    # The tail is reduced to 128 bits. IDs that already fitted keep their value, so a
    # tenant that imported them before keeps matching them.
    tail = 0
    for char in str(seed[8] % 8) + "".join(_ALNUM[b % 62] for b in seed[9:30]):
        tail = tail * 62 + _ALNUM.index(char)
    uid = _base36(when, 13) + _base62(tail % 2**128, 22)
    assert valid_id(uid), uid
    return uid


# --------------------------------------------------------------------------
# Workflows and activities
# --------------------------------------------------------------------------

class Flow:
    """One workflow definition: its variables and its activities."""

    def __init__(self, key, name, description):
        self.key = key
        self.name = name
        self.id = "definition_workflow_" + make_id(key)
        self.description = description
        self.variables = []
        self.scopes = {}
        self.uids = {}
        self.titles = set()
        self.actions = []

    def var(self, scope, name, kind="string", value=None, description="", required=False):
        uid = "variable_workflow_" + make_id(f"{self.key}/variable/{name}")
        default = [] if kind == "array" else ""
        self.variables.append({
            "schema_id": ARRAY_SCHEMA if kind == "array" else f"datatype.{kind}",
            "properties": {
                "value": default if value is None else value,
                "scope": scope,
                "name": name,
                "type": f"datatype.{kind}",
                "description": description,
                "is_required": required,
                "display_on_wizard": False,
                "is_invisible": False,
                "variable_string_format": "text" if scope == "input" and kind == "string" else "",
            },
            "unique_name": uid,
            "object_type": "variable_workflow",
        })
        self.scopes[name] = scope
        self.uids[name] = uid
        return self.ref(name)

    def ref(self, name):
        return f"$workflow.{self.id}.{self.scopes[name]}.{self.uids[name]}$"

    @property
    def started_by(self):
        return f"$workflow.{self.id}.output.started_by$"

    def definition(self):
        return {
            "unique_name": self.id,
            "name": self.name,
            "title": self.name,
            "type": "generic.workflow",
            "base_type": "workflow",
            "variables": self.variables,
            "properties": {
                "atomic": {"is_atomic": False},
                "delete_workflow_instance": False,
                "description": self.description,
                "display_name": self.name,
                "runtime_user": {"target_default": True},
                "target": {"no_target": True},
            },
            "object_type": "definition_workflow",
            "actions": self.actions,
            "categories": [],
        }


class Act(dict):
    """An activity definition; out() and friends build references to its results."""

    @property
    def id(self):
        return self["unique_name"]

    def out(self, *path):
        return f"$activity.{self.id}.output.{'.'.join(path)}$"

    def query(self, name):
        return self.out("script_queries", name)

    def answer(self, label):
        return self.out("prompt_response", label)

    @property
    def item(self):
        return f"$activity.{self.id}.input.source_array[@]$"


def activity(flow, type_, name, title, description, props, base_type="activity", blocks=None, actions=None):
    if title in flow.titles:
        raise ValueError(f"{flow.name}: two activities are titled {title!r}")
    flow.titles.add(title)
    properties = {"continue_on_failure": False, "description": description, "display_name": title,
                  "skip_execution": False}
    properties.update(props)
    act = Act(unique_name="definition_activity_" + make_id(f"{flow.key}/activity/{title}"), name=name, title=title,
              type=type_, base_type=base_type, properties=dict(sorted(properties.items())),
              object_type="definition_activity")
    if blocks is not None:
        act["blocks"] = blocks
    if actions is not None:
        act["actions"] = actions
    return act


class Call(Act):
    """A call of a sub-workflow; out(name) reads one of its output variables."""

    def bind(self, sub):
        self.sub = sub
        return self

    def get(self, name):
        return f"$activity.{self.id}.output.{self.sub.uids[name]}$"


def call(flow, title, sub, inputs, description):
    missing = [n for n, s in sub.scopes.items() if s == "input" and n not in inputs]
    if missing:
        raise ValueError(f"{title}: inputs {missing} of {sub.name} are not set")
    act = activity(flow, "workflow.sub_workflow", sub.name, title, description, {
        "atomic": {},
        "input": {sub.uids[n]: v for n, v in inputs.items()},
        "runtime_user": {"target_default": True},
        "target": {"no_target": True},
        "workflow_id": sub.id,
        "workflow_name": sub.name,
    }, base_type="subworkflow")
    return Call(act).bind(sub)


def python(flow, title, description, script, args, queries, timeout=180):
    """queries: [(variable name, "string" or "array")]. Every argument gets a leading "="
    (removed by the script) so that an empty value still arrives as an argument."""
    return activity(flow, "python3.script", "Execute Python Script", title, description, {
        "action_timeout": timeout,
        "script": script,
        "script_arguments": ["=" + a for a in args],
        "script_queries": [{"script_query": n, "script_query_name": n, "script_query_type": t} for n, t in queries],
    })


def set_vars(flow, title, description, pairs):
    return activity(flow, "core.set_multiple_variables", "Set Variables", title, description, {
        "variables_to_update": [{"variable_to_update": k, "variable_value_new": v} for k, v in pairs],
    })


def prompt(flow, title, description, prompt_title, body, elements, assignee):
    """elements: [(label, "select" or "text", source array or None, multiselect)]."""
    form = []
    for label, kind, source, multi in elements:
        element = {"allow_multiselect": multi, "form_element": kind, "form_label": label, "form_option_label_key": ""}
        if source:
            element["form_source_array"] = source
        form.append(element)
    return activity(flow, "task.prompt_request", "Create Prompt", title, description, {
        "assignee_roles": ["admin"],
        "assignees": [assignee],
        "expiration_date": {"is_relative_time": True, "relative_time": {"duration": 72, "time_units": "hours"}},
        "form_elements": form,
        "prompt_body": body,
        "prompt_title": prompt_title,
        "task_owner": assignee,
        "task_requestor": assignee,
        "wait_for_prompt_response": True,
    })


def condition(flow, title, left, operator, right, actions):
    return activity(flow, "logic.condition_block", "Condition Branch", title, title, {
        "condition": {"left_operand": left, "operator": operator, "right_operand": right},
    }, actions=actions)


def if_then(flow, title, description, left, operator, right, actions):
    return activity(flow, "logic.if_else", "Condition Block", title, description, {"conditions": []},
                    blocks=[condition(flow, f"{title}: Yes", left, operator, right, actions)])


def while_loop(flow, title, description, left, operator, right, actions):
    return activity(flow, "logic.while", "While Loop", title, description, {},
                    blocks=[condition(flow, f"{title}: Repeat", left, operator, right, actions)])


def for_each(flow, title, description, source):
    return activity(flow, "logic.for_each", "For Each", title, description, {"source_array": source}, actions=[])


def completed(flow, title, ok, message):
    return activity(flow, "logic.completed", "Completed", title, message, {
        "completion_type": "succeeded" if ok else "failed-completed",
        "result_message": message,
    })


def http(flow, title, description, method, url, body=None, accept_errors=False):
    props = {
        "action_timeout": 180,
        "allow_auto_redirect": True,
        "allow_headers_redirect": False,
        "continue_on_error_status_code": accept_errors,
        "custom_headers": GITHUB_HEADERS,
        "method": method,
        "relative_url": url,
        "runtime_user": {"override_target_runtime_user": True, "runtime_user_id": GITHUB_KEY},
        "target": {"override_workflow_target": True, "target_id": GITHUB_TARGET},
    }
    if body is not None:
        props.update(body=body, content_type="application/json")
    return activity(flow, "web-service.http_request", "HTTP Request", title, description, props)


def jsonpath(flow, title, description, source, queries, empty_if_missing=False):
    """empty_if_missing: a field the JSON does not have gives "" instead of failing."""
    extra = {"default_value": "", "set_default_value": True} if empty_if_missing else {}
    return activity(flow, "corejava.jsonpathquery", "JSONPath Query", title, description, {
        "action_timeout": 180,
        "input_json": source,
        "jsonpath_queries": [{"jsonpath_query": q, "jsonpath_query_name": n, "jsonpath_query_type": t,
                              "zdate_type_format": "yyyy-MM-dd'T'HH:mm:ssZ", **extra} for n, q, t in queries],
    })


def ssh(flow, title, description, command):
    return activity(flow, "terminal.ssh_command", "Execute Linux/Unix SSH Command", title, description, {
        "action_timeout": 180,
        "command": command,
        "command_timeout": 120,
        "runtime_user": {"target_default": True},
        "target": {"override_workflow_target": True, "target_id": SERVER_TARGET},
    })


# --------------------------------------------------------------------------
# Python scripts
# --------------------------------------------------------------------------

def _module(name):
    """A module's source without its __future__ import and command-line block."""
    text = (HERE / name).read_text(encoding="utf-8")
    text = re.sub(r"^from __future__ import annotations\n", "", text, flags=re.M)
    cut = text.find('\nif __name__ == "__main__":')
    return text if cut < 0 else text[:cut + 1]


def step_script(title, modules, entry, outputs, arrays):
    lines = [
        f"# {title}",
        f"# Generated by scripts/build_workflows.py from {', '.join(modules)}.",
        "# Change those files and build again; do not edit this script in Cisco Workflows.",
        '# Every value arrives as a script argument with a leading "=", never inside this code.',
        "from __future__ import annotations",
        "",
    ]
    body = "\n\n".join(_module(m) for m in modules)
    footer = ["", "", "import json", "import sys", "",
              '_args = [a[1:] if a.startswith("=") else a for a in sys.argv[1:]]',
              f"_out = {entry}(_args)"]
    for name in outputs:
        footer.append(f'{name} = json.loads(_out["{name}"])' if name in arrays else f'{name} = _out["{name}"]')
    return "\n".join(lines) + body.rstrip("\n") + "\n" + "\n".join(footer) + "\n"


def _outputs(module, constant):
    namespace = {}
    source = (HERE / module).read_text(encoding="utf-8")
    match = re.search(rf"^{constant} = \(.*?\)\n", source, flags=re.S | re.M)
    exec(match.group(0), namespace)  # noqa: S102 - a tuple of names from our own file
    return namespace[constant]


READ_ACTIONS = '''# Turns the Dispatcher's list of GitHub changes into an array for the For Each loop.
import json
import sys

_args = [a[1:] if a.startswith("=") else a for a in sys.argv[1:]] + [""]
_items = json.loads(_args[0] or "[]")
if not isinstance(_items, list) or not all(isinstance(i, str) for i in _items):
    raise SystemExit("Actions must be a JSON list of JSON texts")
items = _items
'''

READ_ACTION = '''# Reads one GitHub change: only POST and DELETE requests under /repos/ are allowed.
import json
import sys

_args = [a[1:] if a.startswith("=") else a for a in sys.argv[1:]] + [""]
_action = json.loads(_args[0])
if _action.get("method") not in ("POST", "DELETE") or not str(_action.get("path", "")).startswith("/repos/"):
    raise SystemExit("only POST and DELETE requests under /repos/ are allowed")
method = _action["method"]
path = _action["path"]
body = _action.get("body") or "{}"
'''


# --------------------------------------------------------------------------
# Sub-workflows
# --------------------------------------------------------------------------

def step_flow(key, name, description, modules, entry, outputs_constant, arrays, arg_count):
    flow = Flow(key, name, description)
    flow.var("input", "Command", description="The step to run.", required=True)
    for i in range(1, arg_count + 1):
        flow.var("input", f"Argument {i}", description="Text for the step; see the script for its meaning.")
    outputs = _outputs(modules[-1], outputs_constant)
    for name_ in outputs:
        flow.var("output", name_, "array" if name_ in arrays else "string")
    script = step_script(name, modules, entry, outputs, arrays)
    run = python(flow, f"Run {name}", description, script,
                 [flow.ref("Command")] + [flow.ref(f"Argument {i}") for i in range(1, arg_count + 1)],
                 [(n, "array" if n in arrays else "string") for n in outputs])
    flow.actions += [run, set_vars(flow, "Set Outputs", "Copies the script results to the outputs.",
                                   [(flow.ref(n), run.query(n)) for n in outputs])]
    return flow


def model_step_flow():
    return step_flow(
        "model-step", "GitOps-ModelStep",
        "One step of the GitOps Model Editor: reads, edits and checks a DEFN data model. Runs "
        "gitops_models.py; Command is inputs, needed, collect, start, view, choose, ask, answer, review or decide.",
        ["gitops_models.py"], "workflow_step", "WORKFLOW_OUTPUTS",
        ("records", "fields", "parents", "actions", "options", "paths"), 5)


def dispatch_step_flow():
    return step_flow(
        "dispatch-step", "GitOps-DispatchStep",
        "One step of the GitOps Dispatcher: decides which merged DEFN changes deploy, and when. Runs "
        "gitops_models.py and gitops_dispatch.py; Command is inputs, scan, collect_pr, registries, "
        "collect_registry, job, decide, started or action.",
        ["gitops_models.py", "gitops_dispatch.py"], "dispatch_step", "DISPATCH_OUTPUTS",
        ("numbers", "paths"), 6)


def schedule_flow():
    """The reusable scheduling sub-workflow: asks when a change goes live."""
    flow = Flow("schedule-change", "GitOps-ScheduleChange",
                "Asks the operator when a change goes live: as soon as it is merged, or at a date and time. "
                "Asks again until the answer is valid. Any model editor can call it.")
    flow.var("input", "Assignee", description="Who answers the prompt, for example the editor's started_by.",
             required=True)
    flow.var("input", "Context", description="Markdown shown above the question, for example what changes.")
    flow.var("input", "Default Time Zone", value=DEFAULT_TIMEZONE, description="First time zone in the list.")
    flow.var("local", "Next Step", value="ask")
    flow.var("local", "Error")
    for name in ("When Options", "Dates", "Times", "Time Zones"):
        flow.var("local", name, "array")
    flow.var("output", "Implement At", description="on-merge, or the UTC time such as 2027-02-12T22:00:00Z.")
    flow.var("output", "Time Zone", description="The time zone the operator chose.")
    flow.var("output", "Display", description="The chosen time in words, for the pull request.")
    outputs = _outputs("gitops_schedule.py", "SCHEDULE_OUTPUTS")
    arrays = ("when_options", "dates", "times", "timezones")
    script = step_script("GitOps-ScheduleChange", ["gitops_schedule.py"], "schedule_step", outputs, arrays)
    queries = [(n, "array" if n in arrays else "string") for n in outputs]
    view = python(flow, "Build Schedule Prompt", "Lists the dates, times and time zones, and the last error.",
                  script, ["view", flow.ref("Default Time Zone"), flow.ref("Error"), flow.ref("Context")], queries)
    # Every field of a prompt must be filled in, so the date and time are asked in a second
    # prompt, only for a scheduled change.
    ask = prompt(flow, "Ask When", "Asks when the change goes live.", view.query("title"), view.query("body"),
                 [("When", "select", flow.ref("When Options"), False)], flow.ref("Assignee"))
    route = python(flow, "Read When", "As soon as it is merged: done. Otherwise the date and time are asked.",
                   script, ["when", ask.answer("When")], queries)
    ask_date = prompt(flow, "Ask Date and Time", "Asks the date, time and time zone.", view.query("title"),
                      view.query("date_body"),
                      [("Date", "select", flow.ref("Dates"), False), ("Time", "select", flow.ref("Times"), False),
                       ("Timezone", "select", flow.ref("Time Zones"), False)], flow.ref("Assignee"))
    check = python(flow, "Check Schedule", "Turns the answers into a UTC time, or explains what is wrong.", script,
                   ["resolve", WHEN_SCHEDULED, ask_date.answer("Date"), ask_date.answer("Time"),
                    ask_date.answer("Timezone")], queries)

    def keep(title, step):
        return set_vars(flow, title, "Keeps the result, or the error for the next prompt.", [
            (flow.ref("Next Step"), step.query("next_step")), (flow.ref("Error"), step.query("error")),
            (flow.ref("Implement At"), step.query("implement_at")), (flow.ref("Time Zone"), step.query("timezone")),
            (flow.ref("Display"), step.query("display"))])

    loop = while_loop(flow, "Ask Until Valid", "Repeats the prompts until the answer is valid.",
                      flow.ref("Next Step"), "ne", "done", [
                          view,
                          set_vars(flow, "Set Schedule Options", "Fills the dropdowns.", [
                              (flow.ref("When Options"), view.query("when_options")),
                              (flow.ref("Dates"), view.query("dates")), (flow.ref("Times"), view.query("times")),
                              (flow.ref("Time Zones"), view.query("timezones"))]),
                          ask, route, keep("Store When", route),
                          if_then(flow, "If A Time Is Needed", "Asks the date and time of a scheduled change.",
                                  flow.ref("Next Step"), "eq", "date",
                                  [ask_date, check, keep("Store Schedule", check)])])
    flow.actions = [loop]
    return flow


def github_flows():
    """Small GitHub sub-workflows on the GitHub target."""
    get = Flow("github-get-file", "GitOps-GitHub-GetFile",
               "Reads one file and its blob SHA from a branch of a GitHub repository. A missing file does not "
               "fail it: Status Code is then 404 and the content is empty, so the caller can explain.")
    repo, ref, path = (get.var("input", n, required=True) for n in ("Repository", "Ref", "File Path"))
    get.var("output", "Content Base64")
    get.var("output", "SHA")
    get.var("output", "Status Code", "integer", value=0, description="HTTP status code of the GitHub reply.")
    read = http(get, "Get Repository Content", "GET /repos/{repository}/contents/{file path}?ref={ref}.",
                "GET", f"/repos/{repo}/contents/{path}?ref={ref}", accept_errors=True)
    fields = jsonpath(get, "Extract Content and SHA", "Reads the content and sha fields.", read.out("response_body"),
                      [("content", "$.content", "string"), ("sha", "$.sha", "string")], empty_if_missing=True)
    get.actions = [read, fields, set_vars(get, "Set Outputs", "Copies the content, SHA and status to the outputs.", [
        (get.ref("Content Base64"), fields.out("jsonpath_queries", "content")),
        (get.ref("SHA"), fields.out("jsonpath_queries", "sha")),
        (get.ref("Status Code"), read.out("status_code"))])]

    branch = Flow("github-create-branch", "GitOps-GitHub-CreateBranch",
                  "Creates a branch at the head of another branch.")
    repo, base, new = (branch.var("input", n, required=True) for n in ("Repository", "Base Branch", "New Branch"))
    head = http(branch, "Get Base Branch", "GET /repos/{repository}/git/ref/heads/{base branch}.",
                "GET", f"/repos/{repo}/git/ref/heads/{base}")
    sha = jsonpath(branch, "Extract Base SHA", "Reads the commit SHA of the base branch.", head.out("response_body"),
                   [("sha", "$.object.sha", "string")])
    branch.actions = [head, sha, http(
        branch, "Create Branch Ref", "POST /repos/{repository}/git/refs. GitHub answers 422 if the branch exists.",
        "POST", f"/repos/{repo}/git/refs",
        '{"ref": "refs/heads/' + new + '", "sha": "' + sha.out("jsonpath_queries", "sha") + '"}')]

    update = Flow("github-update-file", "GitOps-GitHub-UpdateFile",
                  "Commits new content of one file to a branch. Text inputs must already be JSON-escaped.")
    repo, path, br, content, blob, message = (update.var("input", n, required=True) for n in (
        "Repository", "File Path", "Branch", "Content Base64", "File SHA", "Commit Message JSON"))
    update.var("output", "Commit SHA")
    put = http(update, "Update File Contents",
               "PUT /repos/{repository}/contents/{file path}. GitHub refuses it when File SHA is not current.",
               "PUT", f"/repos/{repo}/contents/{path}",
               '{"message": "' + message + '", "content": "' + content + '", "sha": "' + blob
               + '", "branch": "' + br + '"}')
    commit = jsonpath(update, "Extract Commit SHA", "Reads the new commit SHA.", put.out("response_body"),
                      [("sha", "$.commit.sha", "string")])
    update.actions = [put, commit, set_vars(update, "Set Outputs", "Copies the commit SHA to the output.",
                                            [(update.ref("Commit SHA"), commit.out("jsonpath_queries", "sha"))])]

    pull = Flow("github-create-pull-request", "GitOps-GitHub-CreatePullRequest",
                "Opens a pull request. Title and description must already be JSON-escaped.")
    repo, head_, base, title, body = (pull.var("input", n, required=True) for n in (
        "Repository", "Head Branch", "Base Branch", "Title JSON", "Description JSON"))
    pull.var("output", "Pull Request URL")
    pull.var("output", "Pull Request Number")
    post = http(pull, "Create Pull Request", "POST /repos/{repository}/pulls.", "POST", f"/repos/{repo}/pulls",
                '{"title": "' + title + '", "head": "' + head_ + '", "base": "' + base + '", "body": "' + body + '"}')
    pr = jsonpath(pull, "Extract Pull Request", "Reads the number and web address.", post.out("response_body"),
                  [("url", "$.html_url", "string"), ("number", "$.number", "string")])
    pull.actions = [post, pr, set_vars(pull, "Set Outputs", "Copies the number and address to the outputs.", [
        (pull.ref("Pull Request URL"), pr.out("jsonpath_queries", "url")),
        (pull.ref("Pull Request Number"), pr.out("jsonpath_queries", "number"))])]
    return get, branch, update, pull


def apply_flow():
    """Applies the label and comment changes the Dispatcher decided, in order."""
    flow = Flow("github-apply-actions", "GitOps-GitHub-ApplyActions",
                "Applies a list of GitHub changes (add or remove a label, add a comment) in order.")
    flow.var("input", "Actions", description="JSON list; each entry is a JSON text with method, path and body.",
             required=True)
    flow.var("local", "Items", "array")
    read = python(flow, "Read Actions", "Turns the JSON list into an array.", READ_ACTIONS, [flow.ref("Actions")],
                  [("items", "array")])
    loop = for_each(flow, "For Each Action", "Applies one change at a time, in order.", flow.ref("Items"))
    one = python(flow, "Read Action", "Reads the method, path and body of one change.", READ_ACTION, [loop.item],
                 [("method", "string"), ("path", "string"), ("body", "string")])
    loop["actions"] += [
        one,
        if_then(flow, "If POST", "Adds a label or a comment.", one.query("method"), "eq", "POST", [
            http(flow, "POST To GitHub", "Adds a label or a comment.", "POST", one.query("path"), one.query("body"))]),
        if_then(flow, "If DELETE", "Removes a label. A label that is already gone (404) is fine.",
                one.query("method"), "eq", "DELETE", [
                    http(flow, "DELETE On GitHub", "Removes a label.", "DELETE", one.query("path"),
                         accept_errors=True)]),
    ]
    flow.actions = [read, set_vars(flow, "Set Items", "Stores the array.", [(flow.ref("Items"), read.query("items"))]),
                    loop]
    return flow


# --------------------------------------------------------------------------
# Main workflows
# --------------------------------------------------------------------------

def stop_on_error(flow, title, step, what):
    return if_then(flow, title, f"Stops the workflow when {what} fails.", step.get("next_step"), "eq", "error",
                   [completed(flow, f"{title}: Failed", False, f"{what} failed: " + step.get("error"))])


EDITOR_HELP = """

---
**How to use this form**

Every field must be filled in; choose `-` where a field does not apply.

- **Action**: what to do next. *review and submit* ends the editing and shows the difference.
- **Records**: the records to update or remove. Choose `-` when you add a record.
- **Fields**: the fields to change when you update records. Choose `-` when you add or remove.
- **Parent**: where a new record goes, for example the leaf of a new port. Choose `-` unless you add.

Each change is checked at once. Nothing is written to GitHub until you confirm the pull request."""


def editor_flow(step, schedule, get, branch, update, pull):
    flow = Flow("model-editor", "GitOps-ModelEditor",
                "Network operator editor for DEFN data models in GitHub. Shows the current values of a model, "
                "for example the ports of each leaf in DEFN-CLIENT-PORTS.j2, on a branch chosen from a list, "
                "lets the operator update, add or "
                "remove records field by field, asks when the change goes live, and opens a pull request. "
                "It never writes to the chosen branch itself, and never changes FUNC or FABRIC templates.")
    repo = flow.var("input", "Repository", value=DEFAULT_REPOSITORY, required=True,
                    description="GitHub repository as owner/name.")
    model = flow.var("input", "Model Path", value=DEFAULT_MODEL, required=True,
                     description="Path of the DEFN data model file, under Projects/<fabric>/.")
    # The branch is not a run input: a run input's choices are fixed when the workflow is
    # built, so the branches GitHub lists are offered in the "Choose Branch" prompt.
    base = flow.var("local", "Branch", description="Branch the model is read from and the pull request goes to.")
    flow.var("local", "Branch Step", value="ask")
    flow.var("local", "Branch Note")
    flow.var("local", "Branches", "array")
    for name in ("Files", "State", "Next Step", "Last Error"):
        flow.var("local", name)
    flow.var("local", "Editing", value="true")
    for name in ("Paths", "Records", "Fields", "Parents", "Actions", "Options"):
        flow.var("local", name, "array")
    flow.var("local", "Decisions", "array", value=["create pull request", "cancel"])
    flow.var("output", "Pull Request URL")

    def ms(title, description, command, *args):
        inputs = {"Command": command}
        inputs.update({f"Argument {i}": a for i, a in enumerate(args, 1)})
        inputs.update({f"Argument {i}": "" for i in range(len(args) + 1, 6)})
        return call(flow, title, step, inputs, description)

    def read_file(title, path):
        return call(flow, title, get, {"Repository": repo, "Ref": base, "File Path": path},
                    "Reads a file and its blob SHA from the branch.")

    check = ms("Check Inputs", "Checks the repository and model path, and finds the fabric registry.",
               "inputs", repo, "", model)
    repo_info = http(flow, "Read Repository", "GET /repos/{repository}: its default branch.", "GET",
                     f"/repos/{repo}", accept_errors=True)
    branch_list = http(flow, "List Branches", "GET /repos/{repository}/branches: the first 100 branches.", "GET",
                       f"/repos/{repo}/branches?per_page=100", accept_errors=True)
    branches = ms("Build Branch List", "Puts the default branch first, or explains why GitHub refused.", "branches",
                  repo, repo_info.out("status_code"), repo_info.out("response_body"),
                  branch_list.out("status_code"), branch_list.out("response_body"))
    pick = prompt(flow, "Choose Branch", "Asks which branch to edit.", branches.get("title"),
                  flow.ref("Branch Note") + "\n\n" + branches.get("body"),
                  [("Branch", "select", flow.ref("Branches"), False)], flow.started_by)
    picked = ms("Check Branch", "Checks the chosen branch.", "branch", pick.answer("Branch"))
    branch_loop = while_loop(flow, "Branch Loop", "Asks until a valid branch is chosen.", flow.ref("Branch Step"),
                             "ne", "done", [
                                 pick, picked,
                                 set_vars(flow, "Store Branch", "Keeps the branch, or the reason to ask again.", [
                                     (base, picked.get("value")), (flow.ref("Branch Step"), picked.get("next_step")),
                                     (flow.ref("Branch Note"), picked.get("body"))])])
    registry = read_file("Read Registry", check.get("value"))
    needed = ms("List Needed Files", "Lists the model file and the files its dropdowns and secrets come from.",
                "needed", registry.get("Content Base64"), check.get("value"), model, registry.get("Status Code"))
    files = for_each(flow, "Read Each File", "Reads every needed file.", flow.ref("Paths"))
    one = read_file("Read File", files.item)
    collect = ms("Collect File", "Adds the file to the set of files.", "collect", flow.ref("Files"), files.item,
                 one.get("Content Base64"), one.get("Status Code"))
    files["actions"] += [one, collect, stop_on_error(flow, "Stop On Unreadable File", collect, "Reading a file"),
                         set_vars(flow, "Store File", "Keeps the set of files.",
                                  [(flow.ref("Files"), collect.get("value"))])]
    model_file = read_file("Read Model SHA", model)
    start = ms("Start Session", "Reads the model and starts the editing session.", "start", check.get("value"),
               registry.get("Content Base64"), model, flow.ref("Files"), model_file.get("SHA"))

    view = ms("Show Model", "Builds the table of current values and the dropdowns.", "view", flow.ref("State"))
    choose = prompt(flow, "Choose Change", "Shows the model and asks what to change.", view.get("title"),
                    view.get("body") + EDITOR_HELP,
                    [("Action", "select", flow.ref("Actions"), False),
                     ("Records", "select", flow.ref("Records"), True),
                     ("Fields", "select", flow.ref("Fields"), True),
                     ("Parent", "select", flow.ref("Parents"), False)], flow.started_by)
    chosen = ms("Apply Choice", "Checks the choice; removes records at once, or queues the fields to ask.",
                "choose", flow.ref("State"), choose.answer("Records"), choose.answer("Action"),
                choose.answer("Fields"), choose.answer("Parent"))
    ask = ms("Show Field", "Explains the next field and lists its allowed values.", "ask", flow.ref("State"))
    # Every field of a prompt must be filled in, so a field is asked with a list or with a
    # text box, never both: input_kind says which.
    from_list = prompt(flow, "Set Field From List", "Asks for the value of a field that has a list.",
                       ask.get("title"), ask.get("body"), [("Choose", "select", flow.ref("Options"), True)],
                       flow.started_by)
    chosen_value = ms("Apply Chosen Value", "Checks the value; applies the change after the last field.", "answer",
                      flow.ref("State"), from_list.answer("Choose"), "")
    by_typing = prompt(flow, "Set Field By Typing", "Asks for the value of a field that is typed.",
                       ask.get("title"), ask.get("body"), [("Value", "text", None, False)], flow.started_by)
    typed_value = ms("Apply Typed Value", "Checks the value; applies the change after the last field.", "answer",
                     flow.ref("State"), "", by_typing.answer("Value"))

    def keep_field(title, step):
        return set_vars(flow, title, "Keeps the new state.", [
            (flow.ref("State"), step.get("state")), (flow.ref("Next Step"), step.get("next_step")),
            (flow.ref("Editing"), step.get("editing")), (flow.ref("Last Error"), step.get("error"))])

    field_loop = while_loop(flow, "Field Loop", "Asks one field at a time.", flow.ref("Next Step"), "eq", "ask", [
        ask, stop_on_error(flow, "Stop On Field Error", ask, "Showing the field"),
        set_vars(flow, "Set Field Options", "Fills the dropdown.", [(flow.ref("Options"), ask.get("options"))]),
        if_then(flow, "If The Field Has A List", "Asks with a list.", ask.get("input_kind"), "eq", "choose",
                [from_list, chosen_value, keep_field("Store Chosen Value", chosen_value)]),
        if_then(flow, "If The Field Is Typed", "Asks with a text box.", ask.get("input_kind"), "eq", "type",
                [by_typing, typed_value, keep_field("Store Typed Value", typed_value)])])
    edit_loop = while_loop(flow, "Edit Loop", "Repeats until the operator reviews or cancels.",
                           flow.ref("Editing"), "eq", "true", [
                               view, stop_on_error(flow, "Stop On View Error", view, "Showing the model"),
                               set_vars(flow, "Set Choices", "Fills the dropdowns.", [
                                   (flow.ref("Records"), view.get("records")),
                                   (flow.ref("Fields"), view.get("fields")),
                                   (flow.ref("Parents"), view.get("parents")),
                                   (flow.ref("Actions"), view.get("actions"))]),
                               choose, chosen,
                               set_vars(flow, "Store Choice", "Keeps the new state.", [
                                   (flow.ref("State"), chosen.get("state")),
                                   (flow.ref("Next Step"), chosen.get("next_step")),
                                   (flow.ref("Editing"), chosen.get("editing")),
                                   (flow.ref("Last Error"), chosen.get("error"))]),
                               field_loop,
                           ])

    when = call(flow, "Schedule Change", schedule, {
        "Assignee": flow.started_by,
        "Context": f"**Change to** `{model}` in `{repo}`, branch `{base}`.",
        "Default Time Zone": DEFAULT_TIMEZONE,
    }, "Asks when the change goes live.")
    review = ms("Prepare Pull Request", "Builds the difference, commit message, pull request text and branch name.",
                "review", flow.ref("State"), flow.started_by, when.get("Implement At"), when.get("Time Zone"),
                when.get("Display"))
    confirm = prompt(flow, "Review Change", "Shows the difference and asks for confirmation.",
                     "GitOps Model Editor: review the change", review.get("body"),
                     [("Decision", "select", flow.ref("Decisions"), False)], flow.started_by)
    decision = ms("Read Decision", "Reads the operator's decision.", "decide", confirm.answer("Decision"))
    new_branch = call(flow, "Create Branch", branch, {
        "Repository": repo, "Base Branch": base, "New Branch": review.get("branch_name")},
        "Creates the change branch from the chosen branch.")
    commit = call(flow, "Commit Model", update, {
        "Repository": repo, "File Path": review.get("value"), "Branch": review.get("branch_name"),
        "Content Base64": review.get("content_b64"), "File SHA": model_file.get("SHA"),
        "Commit Message JSON": review.get("commit_message_json")}, "Commits the edited model to the change branch.")
    opened = call(flow, "Open Pull Request", pull, {
        "Repository": repo, "Head Branch": review.get("branch_name"), "Base Branch": base,
        "Title JSON": review.get("pr_title_json"), "Description JSON": review.get("pr_body_json")},
        "Opens the pull request into the chosen branch.")

    flow.actions = [
        check, stop_on_error(flow, "Stop On Bad Inputs", check, "Checking the inputs"),
        repo_info, branch_list,
        branches, stop_on_error(flow, "Stop On Unreadable Repository", branches, "Listing the branches"),
        set_vars(flow, "Set Branch Options", "Fills the branch dropdown.",
                 [(flow.ref("Branches"), branches.get("options"))]),
        branch_loop,
        registry,
        needed, stop_on_error(flow, "Stop On Bad Registry", needed, "Reading the registry"),
        set_vars(flow, "Set File List", "Stores the files to read.", [(flow.ref("Paths"), needed.get("paths"))]),
        files,
        model_file,
        start, stop_on_error(flow, "Stop On Bad Model", start, "Reading the model"),
        set_vars(flow, "Store Session", "Keeps the editing session.", [
            (flow.ref("State"), start.get("state")), (flow.ref("Next Step"), start.get("next_step"))]),
        edit_loop,
        if_then(flow, "Stop When Cancelled", "Ends without writing to GitHub.", flow.ref("Next Step"), "eq", "cancel",
                [completed(flow, "Completed: Cancelled", True, "Cancelled. Nothing was written to GitHub.")]),
        if_then(flow, "Stop On Broken Session", "Ends when the editing session cannot go on.",
                flow.ref("Next Step"), "eq", "error",
                [completed(flow, "Completed: Session Failed", False,
                           "The editing session failed: " + flow.ref("Last Error"))]),
        when,
        review, stop_on_error(flow, "Stop On Review Error", review, "Preparing the pull request"),
        if_then(flow, "Stop When Nothing Changed", "Ends when the model has no changes.", review.get("changed"), "eq",
                "false", [completed(flow, "Completed: No Change", True,
                                    "No change: the model already has these values. Nothing was written to GitHub.")]),
        confirm, decision,
        if_then(flow, "Stop When Not Confirmed", "Ends without writing to GitHub.", decision.get("next_step"), "ne",
                "create", [completed(flow, "Completed: Not Confirmed", True,
                                     "Cancelled at review. Nothing was written to GitHub.")]),
        new_branch, commit, opened,
        set_vars(flow, "Set Output", "Returns the pull request address.",
                 [(flow.ref("Pull Request URL"), opened.get("Pull Request URL"))]),
        completed(flow, "Completed: Pull Request Opened", True,
                  "Pull request opened: " + opened.get("Pull Request URL")
                  + ". Merge it to deploy the change at the chosen time."),
    ]
    return flow


def dispatcher_flow(step, apply):
    flow = Flow("dispatcher", "GitOps-Dispatcher",
                "Deploys merged DEFN data-model changes. Run it every 15 minutes (schedule rule) and on every push "
                "to main (webhook rule). It labels each merged pull request (gitops-pending, gitops-deploying, "
                "gitops-deployed, gitops-failed, gitops-reschedule or gitops-none) and, when a change is due, "
                "starts gitops-run.sh on the Script Server over SSH: Ansible stage 06 for the changed DEFN files "
                "and stage 09 for the affected devices.")
    repo = flow.var("input", "Repository", value=DEFAULT_REPOSITORY, required=True,
                    description="GitHub repository as owner/name.")
    runner = flow.var("input", "Runner", value=DEFAULT_RUNNER, required=True,
                      description="Path of gitops-run.sh on the Script Server.")
    for name, value in (("Pull Requests", "[]"), ("Details", "{}"), ("Registries", "{}"), ("Job Status", "")):
        flow.var("local", name, value=value)
    flow.var("local", "Numbers", "array")
    flow.var("local", "Registry Paths", "array")

    def ds(title, description, command, *args):
        inputs = {"Command": command}
        inputs.update({f"Argument {i}": a for i, a in enumerate(args, 1)})
        inputs.update({f"Argument {i}": "" for i in range(len(args) + 1, 7)})
        return call(flow, title, step, inputs, description)

    check = ds("Check Inputs", "Checks the repository and runner path.", "inputs", repo, runner)
    listing = http(flow, "List Merged Pull Requests",
                   "GraphQL: number, merge time and labels of the 100 most recently updated merged pull requests.",
                   "POST", "/graphql", check.get("body"))
    scan = ds("Find Pull Requests", "Picks the merged pull requests that are new, waiting or deploying.", "scan",
              listing.out("response_body"))
    prs = for_each(flow, "For Each Pull Request", "Reads the description and changed files of each one.",
                   flow.ref("Numbers"))
    detail = http(flow, "Read Pull Request", "GraphQL: the description and changed file paths.", "POST", "/graphql",
                  '{"query": ' + json.dumps(PR_QUERY) + ', "variables": {"owner": "' + check.get("owner")
                  + '", "name": "' + check.get("name") + '", "number": ' + prs.item + '}}')
    collect = ds("Collect Pull Request", "Adds the description and files to the set.", "collect_pr",
                 flow.ref("Details"), prs.item, detail.out("response_body"))
    prs["actions"] += [detail, collect, set_vars(flow, "Store Pull Request", "Keeps the set.",
                                                 [(flow.ref("Details"), collect.get("value"))])]
    find = ds("Find Registries", "Finds the gitops.yml of each fabric the changes touch.", "registries",
              flow.ref("Details"))
    regs = for_each(flow, "For Each Registry", "Reads each gitops.yml from main.", flow.ref("Registry Paths"))
    reg = http(flow, "Read Registry", "GET /repos/{repository}/contents/{path}?ref=main. A missing file is skipped.",
               "GET", f"/repos/{repo}/contents/{regs.item}?ref=main", accept_errors=True)
    keep = ds("Collect Registry", "Adds the registry to the set.", "collect_registry", flow.ref("Registries"),
              regs.item, reg.out("status_code"), reg.out("response_body"))
    regs["actions"] += [reg, keep, set_vars(flow, "Store Registry", "Keeps the set.",
                                            [(flow.ref("Registries"), keep.get("value"))])]
    job = ds("Find Running Job", "Finds the deployment that is running, if any.", "job", flow.ref("Pull Requests"),
             runner)
    status = ssh(flow, "Get Job Status", "Asks gitops-run.sh whether the running deployment has finished.",
                 job.get("command"))
    decide = ds("Decide", "Decides the label changes and the deployment to start.", "decide", repo,
                flow.ref("Pull Requests"), flow.ref("Details"), flow.ref("Registries"), flow.ref("Job Status"),
                runner)
    start = ssh(flow, "Start Deployment", "Starts gitops-run.sh for the due changes.", decide.get("start_command"))
    reply = ds("Read Start Reply", "Turns the reply of gitops-run.sh into label changes.", "started", repo,
               start.out("response_body"), decide.get("start_prs"))

    flow.actions = [
        check, stop_on_error(flow, "Stop On Bad Inputs", check, "Checking the inputs"),
        listing,
        scan, stop_on_error(flow, "Stop On Bad List", scan, "Reading the pull requests"),
        set_vars(flow, "Store Pull Requests", "Keeps the list and the numbers to look at.", [
            (flow.ref("Pull Requests"), scan.get("value")), (flow.ref("Numbers"), scan.get("numbers"))]),
        prs,
        find,
        set_vars(flow, "Store Registry Paths", "Keeps the paths.", [(flow.ref("Registry Paths"), find.get("paths"))]),
        regs,
        job, stop_on_error(flow, "Stop On Bad Runner", job, "Finding the running job"),
        if_then(flow, "If A Job Is Running", "Asks the Script Server about the running deployment.",
                job.get("next_step"), "eq", "status", [
                    status, set_vars(flow, "Store Job Status", "Keeps the reply.",
                                     [(flow.ref("Job Status"), status.out("response_body"))])]),
        decide, stop_on_error(flow, "Stop On Decision Error", decide, "Deciding"),
        call(flow, "Apply Labels", apply, {"Actions": decide.get("actions")},
             "Adds and removes labels and comments on the pull requests."),
        if_then(flow, "If A Change Is Due", "Starts the deployment.", decide.get("next_step"), "eq", "start", [
            start, reply,
            call(flow, "Label Started Changes", apply, {"Actions": reply.get("actions")},
                 "Labels the pull requests gitops-deploying, or gitops-failed when the start failed.")]),
        completed(flow, "Completed: Dispatcher Run", True, "GitOps Dispatcher run finished."),
    ]
    return flow


# --------------------------------------------------------------------------
# Export files
# --------------------------------------------------------------------------

GITHUB_OBJECTS = {
    "targets": {GITHUB_TARGET: {
        "unique_name": GITHUB_TARGET, "name": "GITHUB", "title": "GITHUB", "type": "web-service.endpoint",
        "base_type": "target", "object_type": "definition_target",
        "properties": {"default_runtime_user_id": GITHUB_KEY, "description": "", "disable_certificate_validation": False,
                       "display_name": "GITHUB", "host": "api.github.com", "ignore_proxy": False,
                       "is_https_proxy": False, "no_runtime_user": False, "port": 443, "protocol": "https"}}},
    "runtime_users": {GITHUB_KEY: {
        "unique_name": GITHUB_KEY, "name": "REPO-KEYS", "title": "REPO-KEYS",
        "type": "runtime_user.web-service_bearer_credentials", "base_type": "runtime_user",
        "object_type": "definition_runtime_user",
        "properties": {"bearer_token": "*****", "description": "GitHub token", "display_name": "REPO-KEYS"}}},
}
SERVER_OBJECTS = {
    "targets": {SERVER_TARGET: {
        "unique_name": SERVER_TARGET, "name": SERVER_NAME, "title": SERVER_NAME, "type": "terminal.unix_linux_endpoint",
        "base_type": "target", "object_type": "definition_target",
        "properties": {"ao_remote_id": SERVER_REMOTE, "bash_shell": "/bin/bash", "default_runtime_user_id": SERVER_KEY,
                       "display_name": SERVER_NAME, "host": SERVER_HOST, "port": 22}}},
    "runtime_users": {SERVER_KEY: {
        "unique_name": SERVER_KEY, "name": "script-server-dcloud", "title": "script-server-dcloud",
        "type": "runtime_user.terminal_key_credentials", "base_type": "runtime_user",
        "object_type": "definition_runtime_user",
        "properties": {"display_name": "script-server-dcloud", "key": "*****", "user": "dcloud"}}},
}


def export(main, subs, server=False):
    targets = dict(GITHUB_OBJECTS["targets"])
    users = dict(GITHUB_OBJECTS["runtime_users"])
    if server:
        targets.update(SERVER_OBJECTS["targets"])
        users.update(SERVER_OBJECTS["runtime_users"])
    return {
        "workflow": main.definition(),
        "targets": targets,
        "runtime_users": users,
        "subworkflows": [{"workflow": s.definition()} for s in subs],
        "dependent_workflows": [s.id for s in subs],
    }


def build():
    """{file name: JSON text} of the two exports."""
    step = model_step_flow()
    schedule = schedule_flow()
    github = github_flows()
    editor = editor_flow(step, schedule, *github)
    dstep = dispatch_step_flow()
    apply = apply_flow()
    dispatcher = dispatcher_flow(dstep, apply)
    return {
        EDITOR_FILE: json.dumps(export(editor, [step, schedule, *github]), indent=2) + "\n",
        DISPATCHER_FILE: json.dumps(export(dispatcher, [dstep, apply], server=True), indent=2) + "\n",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="fail if the JSON files are out of date")
    args = parser.parse_args(argv)
    stale = []
    for name, text in build().items():
        path = TEMPLATES / name
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                stale.append(name)
        else:
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path.relative_to(FOLDER)} ({len(text) // 1024} KB)")
    if stale:
        print("out of date, run python3 scripts/build_workflows.py: " + ", ".join(stale), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
