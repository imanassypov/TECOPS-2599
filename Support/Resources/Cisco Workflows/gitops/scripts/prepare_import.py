#!/usr/bin/env python3
"""Fill in the tenant-specific IDs of the GitOps workflows before import.

GitOps-Dispatcher.json reaches the Script Server through an SSH target that
belongs to your tenant's Automation Remote. Its IDs differ per tenant, so the
file holds three placeholders:

  REPLACE_WITH_SCRIPT_SERVER_TARGET_ID       the SSH target (Linux/Unix endpoint)
  REPLACE_WITH_SCRIPT_SERVER_ACCOUNT_KEY_ID  its SSH key account key
  REPLACE_WITH_REMOTE_ID                     the Remote the target uses

This script reads those IDs through the Cisco Workflows API (read only) and
writes import-ready copies of both workflow files to a new folder outside the
repository. It never changes anything in the tenant, and it never saves the API
key. GitOps-ModelEditor.json has no placeholders; it is copied as is.

    python3 scripts/prepare_import.py --organization-id 123456 --output ~/gitops-import
"""
from __future__ import annotations

import argparse
import getpass
import json
import re
import sys
import urllib.error
import urllib.request
import warnings
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1]
FILES = ("GitOps-ModelEditor.json", "GitOps-Dispatcher.json")
MAX_RESPONSE = 10 * 1024 * 1024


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
        self.base = f"https://api.meraki.com/api/automate/organizations/{organization}/v1"
        self.api_key = api_key
        self.opener = urllib.request.build_opener(NoRedirect())

    def get(self, resource):
        request = urllib.request.Request(f"{self.base}/{resource}", method="GET", headers={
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


def _id(value, prefix):
    if not isinstance(value, str) or not re.fullmatch(re.escape(prefix) + r"[0-9A-Za-z]{35}", value):
        raise SetupError(f"missing or invalid {prefix or 'Remote'} ID")
    return value


def _list(value, what):
    if not isinstance(value, list) or not all(isinstance(i, dict) for i in value):
        raise SetupError(f"unexpected {what} reply")
    return value


def discover(client, target_name):
    """{placeholder: ID} for the Script Server target called target_name."""
    targets = [t for t in _list(client.get("targets"), "targets")
               if target_name in (t.get("name"), t.get("title"), (t.get("properties") or {}).get("display_name"))]
    if len(targets) != 1 or targets[0].get("type") != "terminal.unix_linux_endpoint":
        raise SetupError(f"expected one Linux/Unix endpoint target named {target_name!r}; found {len(targets)}")
    target_id = _id(targets[0].get("unique_name"), "definition_target_")
    detail = client.get(f"targets/{target_id}")
    properties = detail.get("properties") if isinstance(detail, dict) else None
    if not isinstance(properties, dict):
        raise SetupError("the target detail has no properties")
    key_id = _id(properties.get("default_runtime_user_id"), "definition_runtime_user_")
    keys = [k for k in _list(client.get("runtime_users"), "account keys") if k.get("unique_name") == key_id]
    if len(keys) != 1 or keys[0].get("type") != "runtime_user.terminal_key_credentials":
        raise SetupError("the target's default account key must be an SSH key account key")
    return {
        "REPLACE_WITH_SCRIPT_SERVER_TARGET_ID": target_id,
        "REPLACE_WITH_SCRIPT_SERVER_ACCOUNT_KEY_ID": key_id,
        "REPLACE_WITH_REMOTE_ID": _id(properties.get("ao_remote_id"), ""),
    }


def render(ids, output):
    output = output.expanduser().resolve()
    repository = FOLDER.parents[3]
    if output == repository or repository in output.parents:
        raise SetupError("choose an output folder outside the repository")
    if output.exists():
        raise SetupError("the output folder already exists; choose a new one")
    texts = {}
    for name in FILES:
        text = (FOLDER / name).read_text(encoding="utf-8")
        for placeholder, value in ids.items():
            text = text.replace(placeholder, value)
        if "REPLACE_WITH_" in text:
            raise SetupError(f"{name} still has a placeholder")
        json.loads(text)
        texts[name] = text
    output.mkdir(mode=0o700, parents=True)
    for name, text in texts.items():
        with (output / name).open("x", encoding="utf-8") as out:
            out.write(text)
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--organization-id", required=True, help="Meraki Dashboard organization ID")
    parser.add_argument("--output", type=Path, default=Path.home() / "gitops-import")
    parser.add_argument("--server-target", default="TECOPS Script Server",
                        help="name of the SSH target of the Script Server")
    args = parser.parse_args(argv)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            api_key = getpass.getpass("Meraki Dashboard API key (not saved): ")
        output = render(discover(Client(args.organization_id, api_key), args.server_target), args.output)
    except getpass.GetPassWarning:
        print("Setup failed: run this in a terminal, so the API key is not shown.", file=sys.stderr)
        return 1
    except (SetupError, OSError, ValueError, EOFError) as error:
        print(f"Setup failed: {error}", file=sys.stderr)
        return 1
    print(f"Import-ready files are in {output}. Nothing in the tenant was changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
