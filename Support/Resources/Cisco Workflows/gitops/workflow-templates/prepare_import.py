#!/usr/bin/env python3
"""Fill in the tenant-specific IDs of the GitOps workflows before import.

The workflows reach GitHub and the Script Server through targets, and each
target has a default account key. Their IDs differ per tenant, so the JSON
files hold placeholders:

  REPLACE_WITH_GITHUB_TARGET_ID              the GitHub target (HTTP Endpoint, api.github.com)
  REPLACE_WITH_GITHUB_ACCOUNT_KEY_ID         its default account key (HTTP Bearer Authentication)
  REPLACE_WITH_SCRIPT_SERVER_TARGET_ID       the Script Server target (Unix/Linux Endpoint)
  REPLACE_WITH_SCRIPT_SERVER_ACCOUNT_KEY_ID  its default account key (Terminal Key-Based Credentials)
  REPLACE_WITH_REMOTE_ID                     the Remote the Script Server target uses

Both files use the GitHub target; only GitOps-Dispatcher.json uses the Script
Server. The first run finds the targets by name through the Cisco Workflows API
(read only; it asks for a Meraki Dashboard API key, which it never saves),
checks their type and default account key, and saves the IDs it found, which
are not secret, in ../workflow-import/tenant-ids.json. Later runs reuse them and
need no API key; --refresh looks them up again. Every run writes the files to
import into ../workflow-import, which Git ignores, replacing earlier copies. It
never changes anything in the tenant.

    python3 workflow-templates/prepare_import.py --organization-id 123456 --editor-only
    python3 workflow-templates/prepare_import.py --editor-only          # with saved IDs
    python3 workflow-templates/prepare_import.py --organization-id 123456 --refresh
"""
from __future__ import annotations

import argparse
import datetime
import getpass
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import warnings
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent
REPOSITORY = TEMPLATES.parents[4]
# Ignored by Git (see the repository's .gitignore): its files hold tenant IDs.
IMPORT_FOLDER = TEMPLATES.parent / "workflow-import"
# The tenant IDs found by the last lookup (not secret), so that later runs need no API key.
CACHE = IMPORT_FOLDER / "tenant-ids.json"
GITHUB_IDS = ("REPLACE_WITH_GITHUB_TARGET_ID", "REPLACE_WITH_GITHUB_ACCOUNT_KEY_ID")
SERVER_IDS = ("REPLACE_WITH_SCRIPT_SERVER_TARGET_ID", "REPLACE_WITH_SCRIPT_SERVER_ACCOUNT_KEY_ID",
              "REPLACE_WITH_REMOTE_ID")
EDITOR_FILE = "GitOps-ModelEditor.json"
DISPATCHER_FILE = "GitOps-Dispatcher.json"
MAX_RESPONSE = 10 * 1024 * 1024
GITHUB_HOST = "api.github.com"
TYPES = {
    "web-service.endpoint": "HTTP Endpoint",
    "terminal.unix_linux_endpoint": "Unix/Linux Endpoint",
    "runtime_user.web-service_bearer_credentials": "HTTP Bearer Authentication",
    "runtime_user.terminal_key_credentials": "Terminal Key-Based Credentials",
}


class SetupError(Exception):
    """A prerequisite or an API reply could not be verified."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SetupError("the API redirected the request; the API key is not sent on")


class Client:
    def __init__(self, organization, api_key):
        if not re.fullmatch(r"[0-9]+", organization):
            raise SetupError("the organization ID must contain only digits")
        if not api_key or any(c.isspace() for c in api_key):
            raise SetupError("the API key must not be empty or contain spaces")
        # Paths in the Workflows API spec start after this root, for example /v1/targets.
        self.root = f"https://api.meraki.com/api/automate/organizations/{organization}"
        self.base = f"{self.root}/v1"
        self.api_key = api_key
        self.opener = urllib.request.build_opener(NoRedirect())

    def get(self, resource, root=False):
        """GET /v1/<resource>, or GET <resource> under the API root when root is true."""
        url = f"{self.root}{resource}" if root else f"{self.base}/{resource}"
        request = urllib.request.Request(url, method="GET", headers={
            "Authorization": f"Bearer {self.api_key}", "Accept": "application/json"})
        try:
            with self.opener.open(request, timeout=30) as response:
                body = response.read(MAX_RESPONSE + 1)
        except urllib.error.HTTPError as error:
            raise SetupError(f"GET {resource} failed (HTTP {error.code}); check the organization ID, "
                             "the API key and its permissions") from None
        except (urllib.error.URLError, TimeoutError) as error:
            raise SetupError(f"GET {resource} failed ({type(error).__name__}); check the connection") from None
        if len(body) > MAX_RESPONSE:
            raise SetupError(f"GET {resource}: the reply is too large")
        try:
            return json.loads(body)
        except ValueError:
            raise SetupError(f"GET {resource}: the reply is not JSON") from None


def diagnose(client, output, templates=(EDITOR_FILE, DISPATCHER_FILE)):
    """Read-only checks for a failed import: the import state and error of each GitOps
    workflow, and the categories and variable types the templates use. Writes
    tenant-report.json and an export of one existing workflow (a reference for the
    import format) to output; returns lines to print. Nothing in the tenant changes."""
    output = check_output(output)
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    report, lines = {}, []

    def get(resource, root=False):
        try:
            return client.get(resource, root=True) if root else client.get(resource), ""
        except SetupError as error:
            return None, str(error)

    wanted = {}
    for name in templates:
        data = json.loads((TEMPLATES / name).read_text(encoding="utf-8"))
        for flow in [data["workflow"]] + [s["workflow"] for s in data.get("subworkflows") or []]:
            wanted.setdefault("workflows", {})[flow["unique_name"]] = flow["name"]
            for category in flow.get("categories") or []:
                wanted.setdefault("categories", set()).add(category)
            for variable in flow.get("variables") or []:
                if variable["schema_id"].startswith("variable_type_"):
                    wanted.setdefault("variable_types", set()).add(variable["schema_id"])
    # The import state of these workflows, if an import created them.
    for unique_name, flow_name in wanted.get("workflows", {}).items():
        flow, error = get(f"workflows/{unique_name}")
        if not isinstance(flow, dict):
            lines.append(f"workflow {flow_name}: not in the tenant")
            report[unique_name] = error
            continue
        # The workflow as the tenant stored it, to compare with the template (no credentials in it).
        (output / f"tenant-{flow_name}.json").write_text(json.dumps(flow, indent=2) + "\n", encoding="utf-8")
        status = flow.get("status") or {}
        details = status.get("details") or {}
        report[unique_name] = {"name": flow.get("name"), "status": status, "valid": flow.get("valid"),
                               "workflow_valid": flow.get("workflow_valid"),
                               "invalid_properties": flow.get("invalid_properties")}
        text = "; ".join(str(details.get(k)) for k in ("code", "message", "description") if details.get(k))
        invalid = json.dumps(flow.get("invalid_properties"))[:300] if flow.get("invalid_properties") else ""
        lines.append(f"workflow {flow_name}: state {status.get('state')!r}, valid {flow.get('valid')}"
                     + (f", {text}" if text else "") + (f", invalid properties {invalid}" if invalid else ""))
        for act in _walk(flow.get("actions")):
            # subworkflow_valid is false on every activity that is not a sub-workflow call.
            if act.get("valid") is False or act.get("invalid_properties"):
                reasons = json.dumps(act.get("invalid_properties") or {})[:600]
                empty = "" if act.get("properties") else ", stored with no properties"
                lines.append(f"  invalid activity {act.get('title')!r} ({act.get('type')}){empty}: {reasons}")
                report.setdefault("invalid_activities", []).append(
                    {"workflow": flow_name, "title": act.get("title"), "type": act.get("type"),
                     "valid": act.get("valid"), "subworkflow_valid": act.get("subworkflow_valid"),
                     "invalid_properties": act.get("invalid_properties")})
    categories, error = get("categories")
    report["categories"] = [{k: c.get(k) for k in ("id", "unique_name", "name", "category_type")}
                            for c in categories or []] or error
    for unique_name in sorted(wanted.get("categories", ())):
        found = [c for c in categories or [] if unique_name in (c.get("unique_name"), c.get("id"))]
        lines.append(f"category {unique_name}: {'found, ' + str(found[0].get('name')) if found else 'NOT in the tenant'}")
    for type_id in sorted(wanted.get("variable_types", ())):
        found, error = get(f"variable_types/{type_id}")
        report[type_id] = {k: found.get(k) for k in ("id", "unique_name", "name")} if isinstance(found, dict) else error
        lines.append(f"variable type {type_id}: {'found' if isinstance(found, dict) else 'NOT found (' + error + ')'}")
    for resource in ("targets", "runtime_users"):
        items, error = get(resource)
        report[resource] = [{k: i.get(k) for k in ("id", "unique_name", "name", "type")} for i in items or []] or error
    workflows, error = get("workflows")
    report["workflows"] = [{k: w.get(k) for k in ("id", "unique_name", "name")} for w in workflows or []] or error
    lines.append(f"{len(workflows or [])} workflows in the tenant")
    sample = next((w for w in workflows or [] if "github" in str(w.get("name")).lower()), None) \
        or next(iter(workflows or []), None)
    if sample:
        for key in ("id", "unique_name"):
            query = urllib.parse.urlencode({"workflow_id": sample.get(key) or ""})
            exported, error = get(f"/exchange/v1/workflows/export?{query}", root=True)
            if exported is not None:
                path = output / "tenant-export-sample.json"
                path.write_text(json.dumps(exported, indent=2) + "\n", encoding="utf-8")
                lines.append(f"exported workflow {sample.get('name')!r} to {path}")
                break
        else:
            lines.append(f"could not export workflow {sample.get('name')!r}: {error}")
    path = output / "tenant-report.json"
    path.write_text(json.dumps(report, indent=2, default=sorted) + "\n", encoding="utf-8")
    lines.append(f"wrote {path}")
    return lines


def _walk(actions):
    for act in actions or []:
        if isinstance(act, dict):
            yield act
            yield from _walk(act.get("blocks"))
            yield from _walk(act.get("actions"))


def _norm(value, prefix):
    """The ID with its prefix, or None. The API returns some IDs without the prefix
    (a target's default_runtime_user_id, for example); workflow files always use it."""
    if not isinstance(value, str):
        return None
    bare = value[len(prefix):] if prefix and value.startswith(prefix) else value
    return prefix + bare if re.fullmatch(r"[0-9A-Za-z]{20,64}", bare) else None


def _id(value, prefix, what):
    """_norm(value, prefix); IDs are not secret, so a bad one is shown."""
    found = _norm(value, prefix)
    if found:
        return found
    shown = repr(value)[:100] if isinstance(value, (str, int)) else f"a {type(value).__name__}"
    raise SetupError(f"{what}: expected an ID such as {prefix}<letters and digits>, got {shown}")


def _list(value, what):
    if not isinstance(value, list) or not all(isinstance(i, dict) for i in value):
        raise SetupError(f"unexpected {what} reply")
    return value


def _name(obj):
    return (obj.get("properties") or {}).get("display_name") or obj.get("title") or obj.get("name")


KEY_PREFIX = "definition_runtime_user_"


def _key(keys, key_id, target_name, key_type):
    """(ID, name) of the account key key_id. An account key has two ID fields, id and
    unique_name, and the API may give either one, with or without the prefix."""
    found = [k for k in keys if key_id in (_norm(k.get("unique_name"), KEY_PREFIX), _norm(k.get("id"), KEY_PREFIX))]
    bare = key_id[len(KEY_PREFIX):]
    if not found:
        raise SetupError(f"the default account key of target {target_name!r} ({bare}) is not among the "
                         f"{len(keys)} account keys the API lists")
    if len(found) > 1:
        raise SetupError(f"the default account key of target {target_name!r} ({bare}) is listed {len(found)} times")
    if found[0].get("type") != key_type:
        raise SetupError(f"the default account key of target {target_name!r} must be a {TYPES[key_type]} "
                         f"account key ({key_type}), not {found[0].get('type')!r}")
    # Workflow files refer to an account key by its unique_name.
    return _norm(found[0].get("unique_name"), KEY_PREFIX) or key_id, _name(found[0])


def _target(client, targets, keys, name, target_type, key_type):
    """(target ID, key ID, target properties, key name) of the target called name."""
    found = [t for t in targets if name in (t.get("name"), t.get("title"), (t.get("properties") or {}).get("display_name"))]
    if len(found) != 1:
        raise SetupError(f"expected one target named {name!r}; found {len(found)}")
    if found[0].get("type") != target_type:
        raise SetupError(f"target {name!r} must be an {TYPES[target_type]} target ({target_type}), "
                         f"not {found[0].get('type')!r}")
    target_id = _id(found[0].get("unique_name"), "definition_target_", f"target {name!r}")
    detail = client.get(f"targets/{target_id}")
    properties = detail.get("properties") if isinstance(detail, dict) else None
    if not isinstance(properties, dict):
        raise SetupError(f"target {name!r}: the detail has no properties")
    if not properties.get("default_runtime_user_id"):
        raise SetupError(f"target {name!r} has no default account key; choose one in the target's settings")
    key_id = _id(properties.get("default_runtime_user_id"), KEY_PREFIX, f"default account key of target {name!r}")
    key_id, key_name = _key(keys, key_id, name, key_type)
    return target_id, key_id, properties, key_name


def discover(client, github_name, server_name=None):
    """({placeholder: ID}, {ID: name}) for the GitHub target and, if named, the Script Server target."""
    targets = _list(client.get("targets"), "targets")
    keys = _list(client.get("runtime_users"), "account keys")
    target_id, key_id, properties, key_name = _target(
        client, targets, keys, github_name, "web-service.endpoint", "runtime_user.web-service_bearer_credentials")
    host = properties.get("host")
    if host != GITHUB_HOST or properties.get("protocol", "https") != "https":
        raise SetupError(f"target {github_name!r} must use https and host {GITHUB_HOST}, not {host!r}")
    ids = {"REPLACE_WITH_GITHUB_TARGET_ID": target_id, "REPLACE_WITH_GITHUB_ACCOUNT_KEY_ID": key_id}
    names = {target_id: github_name, key_id: key_name}
    if server_name:
        target_id, key_id, properties, key_name = _target(
            client, targets, keys, server_name, "terminal.unix_linux_endpoint", "runtime_user.terminal_key_credentials")
        ids.update({"REPLACE_WITH_SCRIPT_SERVER_TARGET_ID": target_id,
                    "REPLACE_WITH_SCRIPT_SERVER_ACCOUNT_KEY_ID": key_id,
                    "REPLACE_WITH_REMOTE_ID": _id(properties.get("ao_remote_id"), "",
                                                  f"Remote of target {server_name!r}")})
        names.update({target_id: server_name, key_id: key_name})
    return ids, names


def check_output(output):
    """The output folder: workflow-import, or a folder outside the repository, so that
    files with tenant IDs never land in a folder Git tracks."""
    output = output.expanduser().resolve()
    inside = output == REPOSITORY or REPOSITORY in output.parents
    if inside and output != IMPORT_FOLDER.resolve():
        raise SetupError(f"write to {IMPORT_FOLDER.relative_to(REPOSITORY)} (ignored by Git) "
                         "or to a folder outside the repository")
    return output


def render(ids, names, output=IMPORT_FOLDER, files=(EDITOR_FILE, DISPATCHER_FILE)):
    """Write the files with the IDs filled in, and the targets and keys named as in the tenant."""
    output = check_output(output)
    texts = {}
    for name in files:
        text = (TEMPLATES / name).read_text(encoding="utf-8")
        for placeholder, value in ids.items():
            text = text.replace(placeholder, value)
        if "REPLACE_WITH_" in text:
            raise SetupError(f"{name} still has a placeholder")
        data = json.loads(text)
        for section in ("targets", "runtime_users"):
            for uid, obj in (data.get(section) or {}).items():
                if uid in names:
                    obj["name"] = obj["title"] = obj["properties"]["display_name"] = names[uid]
        for key in (data.get("runtime_users") or {}).values():
            for secret in ("bearer_token", "key"):
                if secret in key["properties"] and key["properties"][secret] != "*****":
                    raise SetupError(f"{name} holds a credential; it must hold only *****")
        texts[name] = json.dumps(data, indent=2) + "\n"
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, text in texts.items():
        (output / name).write_text(text, encoding="utf-8")
    return output


def load_cache(path, organization, github_name, server_name):
    """(ids, names, organization, looked-up time) saved by an earlier lookup for these
    targets, or None when there is none or it does not cover them."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("ids"), dict):
        return None
    if organization and data.get("organization_id") != organization:
        return None
    if data.get("github_target") != github_name or (server_name and data.get("server_target") != server_name):
        return None
    needed = GITHUB_IDS + (SERVER_IDS if server_name else ())
    ids = {k: data["ids"].get(k) for k in needed}
    prefixes = {"TARGET": "definition_target_", "ACCOUNT_KEY": "definition_runtime_user_", "REMOTE": ""}
    for placeholder, value in ids.items():
        prefix = next(v for k, v in prefixes.items() if placeholder.endswith(k + "_ID"))
        if _norm(value, prefix) != value:
            return None
    names = {k: v for k, v in (data.get("names") or {}).items() if isinstance(v, str)}
    return ids, names, data.get("organization_id"), data.get("looked_up", "")


def save_cache(path, organization, github_name, server_name, ids, names, when):
    """Save the IDs of a lookup, keeping the Script Server IDs of an earlier one."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("organization_id") != organization:
            data = {}
    except (OSError, ValueError):
        data = {}
    data.update(organization_id=organization, github_target=github_name, looked_up=when)
    if server_name:
        data["server_target"] = server_name
    data["ids"] = {**(data.get("ids") or {}), **ids}
    data["names"] = {**(data.get("names") or {}), **names}
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _ask_key(organization):
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return Client(organization, getpass.getpass("Meraki Dashboard API key (not saved): "))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--organization-id",
                        help="Meraki Dashboard organization ID (needed for the first lookup, --refresh and --diagnose)")
    parser.add_argument("--output", type=Path, default=IMPORT_FOLDER,
                        help="where to write the files (default: ../workflow-import, ignored by Git)")
    parser.add_argument("--github-target", default="GITHUB", help="name of the GitHub target (default GITHUB)")
    parser.add_argument("--server-target", default="TECOPS Script Server",
                        help="name of the Script Server target (default 'TECOPS Script Server')")
    parser.add_argument("--editor-only", action="store_true",
                        help="prepare only GitOps-ModelEditor.json (no Script Server target needed)")
    parser.add_argument("--refresh", action="store_true",
                        help="look the IDs up again in the tenant instead of using the saved ones")
    parser.add_argument("--diagnose", action="store_true",
                        help="after a failed import: check the IDs the templates use against the tenant and "
                             "save an export of one existing workflow (read only)")
    args = parser.parse_args(argv)
    server_name = None if args.editor_only else args.server_target
    files = (EDITOR_FILE,) if args.editor_only else (EDITOR_FILE, DISPATCHER_FILE)
    try:
        if args.diagnose:
            if not args.organization_id:
                raise SetupError("--diagnose needs --organization-id")
            for line in diagnose(_ask_key(args.organization_id), args.output):
                print(line)
            print("Nothing in the tenant was changed.")
            return 0
        cached = None if args.refresh else load_cache(CACHE, args.organization_id, args.github_target, server_name)
        if cached:
            ids, names, organization, when = cached
            print(f"Using the IDs of organization {organization} saved in {CACHE} ({when}); "
                  "add --refresh to look them up again.")
        else:
            if not args.organization_id:
                raise SetupError("give --organization-id: no saved IDs cover these targets yet")
            ids, names = discover(_ask_key(args.organization_id), args.github_target, server_name)
            when = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            save_cache(CACHE, args.organization_id, args.github_target, server_name, ids, names, when)
            print(f"Saved the IDs in {CACHE}; later runs need no API key.")
        output = render(ids, names, args.output, files)
    except getpass.GetPassWarning:
        print("Setup failed: run this in a terminal, so the API key is not shown.", file=sys.stderr)
        return 1
    except (SetupError, OSError, ValueError, EOFError) as error:
        print(f"Setup failed: {error}", file=sys.stderr)
        return 1
    for name in files:
        print(f"wrote {output / name}")
    print("Import these files. Nothing in the tenant was changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
