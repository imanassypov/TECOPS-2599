#!/usr/bin/env python3
"""GitOps model engine: read, edit and check the DEFN data models of a fabric.

Used by the Cisco Workflows GitOps Model Editor and GitOps Dispatcher: the
workflow builder copies this file into their Python script activities.
Needs only the standard library and PyYAML.

A DEFN file keeps its data in Jinja2 blocks such as
``{% set DEFN_CLIENT_PORTS = { ... } %}``. This module reads those blocks
without a Jinja engine and without eval: the Jinja literal is turned into a
Python literal of the same length (``true`` becomes ``True``) and read with
``ast``. An edit replaces only the characters of the changed value, so the
file keeps its own layout and a one-value change is a one-line diff.

Each fabric lists its editable models in a registry file,
``Projects/<fabric>/gitops.yml``. See that file for the format.

Command line:
    python3 gitops_models.py validate --registry Projects/BGP_EVPN/gitops.yml
"""
from __future__ import annotations

import argparse
import ast
import base64
import copy
import datetime
import difflib
import fnmatch
import io
import json
import os
import re
import string
import sys
import tokenize

import yaml

MAX_FILE_BYTES = 512 * 1024

_SET_RE = re.compile(r"\{%-?\s*set\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*-?%\}", re.S)
_COMMENT_RE = re.compile(r"\{#.*?#\}", re.S)
_JINJA_TO_PY = {"true": "True", "false": "False", "none": "None"}
_SAFE_TEXT_RE = re.compile(r"[ -~]*")
_UNSAFE_CHARS = set("'\"\\{}")
_FILE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# The registry may only point at DEFN data files: never at FUNC or FABRIC logic.
_DEFN_FILE_RE = re.compile(r"DEFN-[A-Za-z0-9._-]*\.j2")
_DEFN_PATTERN_RE = re.compile(r"DEFN-[A-Za-z0-9._*?-]*\.j2")
_ID_RE = re.compile(r"[a-z0-9_]+(?:\.[a-z0-9_]+)+")
_SHA_RE = re.compile(r"[0-9a-f]{40}")
_SELECT_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)((?:\[\*\]|\[\d+\]|\.[A-Za-z_][A-Za-z0-9_]*)*)")
_SELECT_STEP_RE = re.compile(r"\[\*\]|\[\d+\]|\.[A-Za-z_][A-Za-z0-9_]*")
_FABRIC_PATH_RE = re.compile(r"Projects/([A-Za-z0-9_-]+)/")
_SCHEDULE_TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:00Z")
_BLOCK_RE = re.compile(r"<!--\s*gitops\s*\n(.*?)-->", re.S)
_HOST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")
_REPO_RE = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
_BRANCH_RE = re.compile(r"(?!-)(?!/)(?!.*//)(?!.*\.\.)(?!.*\.lock$)(?!.*/$)[A-Za-z0-9._/-]{1,100}")
_MODEL_PATH_RE = re.compile(r"Projects/[A-Za-z0-9_-]+/(?:[A-Za-z0-9_-]+/)*DEFN-[A-Za-z0-9._-]+\.j2")

SHAPES = ("device_records", "records", "mapping_list", "scalar")
FIELD_TYPES = ("string", "enum", "bool", "int", "choice")
LABEL_SEP = " · "
MASK = "********"

# "Choose Change" prompt: action labels -> internal action names.
ACTIONS = {
    "update selected": "update",
    "add new": "add",
    "remove selected": "remove",
    "review and submit": "review",
    "cancel": "cancel",
}


class ModelError(ValueError):
    """A data model, registry or requested change is not valid."""


def _need(condition, message):
    if not condition:
        raise ModelError(message)


def _unique(values):
    seen = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen


# --------------------------------------------------------------------------
# Jinja literal blocks
# --------------------------------------------------------------------------

def _mask_comments(text):
    """Blank out {# ... #} comments, keeping every offset in place."""
    return _COMMENT_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


def _to_python(src):
    """Turn a Jinja literal into a Python literal of exactly the same length."""
    lines = src.splitlines(True)
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        raise ModelError("not a literal value") from None
    for tok in tokens:
        if tok.type == tokenize.NAME and tok.string in _JINJA_TO_PY:
            row, col = tok.start
            line = lines[row - 1]
            lines[row - 1] = line[:col] + _JINJA_TO_PY[tok.string] + line[col + len(tok.string):]
    return "".join(lines)


class Block:
    """One {% set NAME = literal %} block: where its literal starts and what it holds."""

    def __init__(self, name, start, src, node, value):
        self.name = name
        self.start = start
        self.src = src
        self.node = node
        self.value = value


def parse_blocks(text, path=""):
    """Return {name: Block} for every {% set %} block. Every block must be a literal."""
    if len(text.encode("utf-8")) > MAX_FILE_BYTES:
        raise ModelError(f"{path}: file is larger than {MAX_FILE_BYTES} bytes")
    masked = _mask_comments(text)
    blocks = {}
    for match in _SET_RE.finditer(masked):
        name = match.group(1)
        start = match.start(2)
        src = text[start:match.end(2)]
        try:
            node = ast.parse(_to_python(src), mode="eval").body
            value = ast.literal_eval(node)
        except (ModelError, SyntaxError, ValueError, TypeError, MemoryError, RecursionError):
            raise ModelError(f"{path}: {name} is not a literal value") from None
        _need(name not in blocks, f"{path}: {name} is set more than once")
        blocks[name] = Block(name, start, src, node, value)
    return blocks


def check_text(value, what="value"):
    """Allow only printable ASCII that is safe inside a single-quoted Jinja literal."""
    _need(isinstance(value, str), f"{what} must be text")
    _need(_SAFE_TEXT_RE.fullmatch(value) is not None and not _UNSAFE_CHARS & set(value),
          f"{what} may use printable ASCII only, without quotes, backslashes or braces")
    return value


def to_jinja(value):
    """Render a Python value as a Jinja literal on one line."""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "none"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return "'" + check_text(value) + "'"
    if isinstance(value, list):
        return "[" + ", ".join(to_jinja(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{to_jinja(k)}: {to_jinja(v)}" for k, v in value.items()) + "}"
    raise ModelError(f"cannot write a value of type {type(value).__name__}")


def _key_value(node, name):
    _need(node is not None, f"{name}: dictionary unpacking is not supported")
    return ast.literal_eval(node)


def _child(node, key, name):
    if isinstance(node, ast.Dict):
        for k, v in zip(node.keys, node.values):
            if _key_value(k, name) == key:
                return v
        raise ModelError(f"{name}: {key} not found")
    if isinstance(node, (ast.List, ast.Tuple)):
        _need(isinstance(key, int) and 0 <= key < len(node.elts), f"{name}: index {key} not found")
        return node.elts[key]
    raise ModelError(f"{name}: cannot look up {key}")


class Document:
    """A DEFN file that can be edited value by value, keeping its own layout."""

    def __init__(self, text, path=""):
        self.path = path
        self.load(text)

    def load(self, text):
        self.text = text
        self.blocks = parse_blocks(text, self.path)

    def has(self, name):
        return name in self.blocks

    def value(self, name):
        _need(name in self.blocks, f"{self.path}: no {{% set {name} %}} block")
        return copy.deepcopy(self.blocks[name].value)

    def get(self, name, path):
        value = self.value(name)
        for key in path:
            value = value[key]
        return value

    # -- positions -----------------------------------------------------------

    def _offset(self, block, lineno, col):
        lines = block.src.splitlines(True)
        before = sum(len(line) for line in lines[:lineno - 1])
        # ast columns count UTF-8 bytes; convert them to characters.
        chars = len(lines[lineno - 1].encode("utf-8")[:col].decode("utf-8", "ignore"))
        return block.start + before + chars

    def _span(self, block, node):
        return (self._offset(block, node.lineno, node.col_offset),
                self._offset(block, node.end_lineno, node.end_col_offset))

    def _locate(self, name, path):
        _need(name in self.blocks, f"{self.path}: no {{% set {name} %}} block")
        block = self.blocks[name]
        node = block.node
        for key in path:
            node = _child(node, key, name)
        return block, node

    # -- edits ----------------------------------------------------------------

    def replace(self, name, path, value):
        """Replace the value at path (a tuple of keys and indexes) in block name."""
        block, node = self._locate(name, path)
        start, end = self._span(block, node)
        self.load(self.text[:start] + to_jinja(value) + self.text[end:])
        _need(self.get(name, path) == value, f"{self.path}: edit of {name} did not give the expected value")

    def append(self, name, path, value, key=None):
        """Add value at the end of the list at path, or under key in the dict at path."""
        block, node = self._locate(name, path)
        if isinstance(node, ast.List) and key is None:
            items = [self._span(block, e) for e in node.elts]
            item_text = self._render_like(block, node.elts[-1] if node.elts else None, value)
        elif isinstance(node, ast.Dict) and key is not None:
            _need(all(_key_value(k, name) != key for k in node.keys), f"{key} already exists")
            items = [(self._span(block, k)[0], self._span(block, v)[1]) for k, v in zip(node.keys, node.values)]
            kv_sep = ": "
            if node.keys:
                kv_sep = self.text[self._span(block, node.keys[-1])[1]:self._span(block, node.values[-1])[0]]
            like = node.values[-1] if node.values else None
            item_text = to_jinja(key) + kv_sep + self._render_like(block, like, value)
        else:
            raise ModelError(f"{self.path}: cannot add to {name}")
        start, end = self._span(block, node)
        if not items:
            new = self.text[:start] + self.text[start] + item_text + self.text[end - 1] + self.text[end:]
        else:
            if len(items) >= 2:
                sep = self.text[items[-2][1]:items[-1][0]]
            else:
                gap = self.text[start + 1:items[0][0]]
                sep = "," + (gap if gap else " ")
            at = items[-1][1]
            new = self.text[:at] + sep + item_text + self.text[at:]
        self.load(new)

    def remove(self, name, path):
        """Remove the list element or dict entry that path points to."""
        _need(bool(path), "cannot remove a whole block")
        block, node = self._locate(name, path[:-1])
        last = path[-1]
        if isinstance(node, ast.List):
            items = [self._span(block, e) for e in node.elts]
            index = last if isinstance(last, int) else -1
        elif isinstance(node, ast.Dict):
            keys = [_key_value(k, name) for k in node.keys]
            index = keys.index(last) if last in keys else -1
            items = [(self._span(block, k)[0], self._span(block, v)[1]) for k, v in zip(node.keys, node.values)]
        else:
            raise ModelError(f"{self.path}: cannot remove from {name}")
        _need(0 <= index < len(items), f"{last} not found")
        if len(items) == 1:
            start, end = self._span(block, node)
            new = self.text[:start] + self.text[start] + self.text[end - 1] + self.text[end:]
        elif index < len(items) - 1:
            new = self.text[:items[index][0]] + self.text[items[index + 1][0]:]
        else:
            new = self.text[:items[index - 1][1]] + self.text[items[index][1]:]
        self.load(new)

    def set_list(self, name, path, items):
        """Make the list at path equal items. Changed items are replaced in place,
        so the list keeps its layout; extra items are added or removed at the end."""
        current = self.get(name, path)
        _need(isinstance(current, list), f"{name} is not a list")
        if current == items:
            return
        path = tuple(path)
        for index in range(min(len(current), len(items))):
            if current[index] != items[index]:
                self.replace(name, path + (index,), items[index])
        for index in range(len(current) - 1, len(items) - 1, -1):
            self.remove(name, path + (index,))
        for item in items[len(current):]:
            self.append(name, path, item)
        _need(self.get(name, path) == items, f"{self.path}: edit of {name} did not give the expected list")

    def _render_like(self, block, like, value):
        """Render value; a dict with the same keys as like copies like's layout."""
        if (isinstance(value, dict) and isinstance(like, ast.Dict)
                and all(k is not None for k in like.keys)
                and [_key_value(k, block.name) for k in like.keys] == list(value)):
            start, end = self._span(block, like)
            text = self.text[start:end]
            for key, node in reversed(list(zip(value, like.values))):
                vs, ve = self._span(block, node)
                text = text[:vs - start] + to_jinja(value[key]) + text[ve - start:]
            return text
        return to_jinja(value)


def select(doc, expression):
    """Evaluate a BLOCK[*].field[*]-style expression against a Document."""
    match = _SELECT_RE.fullmatch(expression or "")
    _need(match is not None, f"bad select expression {expression!r}")
    values = [doc.value(match.group(1))]
    try:
        for step in _SELECT_STEP_RE.findall(match.group(2)):
            found = []
            for value in values:
                if step == "[*]":
                    found.extend(value.values() if isinstance(value, dict) else value)
                elif step.startswith("["):
                    found.append(value[int(step[1:-1])])
                else:
                    found.append(value[step[1:]])
            values = found
    except (KeyError, IndexError, TypeError):
        raise ModelError(f"select {expression!r} does not match the data in {doc.path}") from None
    return values


# --------------------------------------------------------------------------
# Named validators
# --------------------------------------------------------------------------

_IFACE_SINGLE = re.compile(r"[A-Za-z][A-Za-z-]*\d+(?:/\d+)*")
_IFACE_RANGE = re.compile(r"([A-Za-z][A-Za-z-]*(?:\d+/)+)(\d+)-(\d+)")
_IFACE_SLOT = re.compile(r"([A-Za-z][A-Za-z-]*(?:\d+/)+)(\d+)")


def expand_ports(port):
    """GigabitEthernet1/0/3-5 -> {('gigabitethernet1/0/', 3), ...}."""
    match = _IFACE_RANGE.fullmatch(port)
    if match:
        prefix = match.group(1).lower()
        return {(prefix, n) for n in range(int(match.group(2)), int(match.group(3)) + 1)}
    match = _IFACE_SLOT.fullmatch(port)
    if match:
        return {(match.group(1).lower(), int(match.group(2)))}
    return {(port.lower(), None)}


def _v_interface(value):
    match = _IFACE_RANGE.fullmatch(value)
    if match:
        low, high = int(match.group(2)), int(match.group(3))
        if low >= high:
            return "range must go from a lower to a higher port number"
        if high - low > 96:
            return "range is longer than 96 ports"
        return None
    if _IFACE_SINGLE.fullmatch(value):
        return None
    return "must be an interface name such as GigabitEthernet1/0/3, or a range such as GigabitEthernet1/0/10-12"


def _v_ios_description(value):
    if value != value.strip():
        return "must not start or end with a space"
    return None


FIELD_VALIDATORS = {
    "interface": _v_interface,
    "ios_description": _v_ios_description,
}


def _mv_client_port_vlans(model):
    errors = []
    for rec in model.records():
        mode = rec.values.get("mode")
        vlans = [v for v in str(rec.values.get("vlan") or "").split(",") if v]
        if mode == "access" and len(vlans) != 1:
            errors.append(f"{rec.label}: an access port needs exactly one VLAN")
        if mode == "trunk" and not vlans:
            errors.append(f"{rec.label}: a trunk port needs at least one VLAN")
    return errors


def _mv_port_overlap(model):
    errors = []
    groups = {}
    for rec in model.records():
        groups.setdefault(rec.parent, []).append(rec)
    for parent, recs in groups.items():
        seen = {}
        for rec in recs:
            port = rec.values.get(model.key)
            if not isinstance(port, str):
                continue
            for item in sorted(expand_ports(port), key=str):
                if item in seen and seen[item] != port:
                    errors.append(f"{parent}: {port} overlaps {seen[item]}")
                    break
                seen[item] = port
    return errors


MODEL_VALIDATORS = {
    "client_port_vlans": _mv_client_port_vlans,
    "port_overlap": _mv_port_overlap,
}


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------

def registry_path_for(path):
    """Projects/<fabric>/... -> Projects/<fabric>/gitops.yml"""
    match = _FABRIC_PATH_RE.match(path or "")
    _need(match is not None, f"{path} is not inside Projects/<fabric>/")
    return f"Projects/{match.group(1)}/gitops.yml"


class Registry:
    """A fabric's gitops.yml: its models, file rules, pipelines and secrets."""

    def __init__(self, text, path="gitops.yml"):
        self.path = path
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise ModelError(f"{path}: not valid YAML ({exc.__class__.__name__})") from None
        _need(isinstance(data, dict), f"{path}: must be a mapping")
        _need(data.get("version") == 1, f"{path}: version must be 1")
        self.data = data
        self._check()

    # -- schema --------------------------------------------------------------

    def _check(self):
        p = self.path
        fabric = self.data.get("fabric")
        _need(isinstance(fabric, dict), f"{p}: fabric is missing")
        for key in ("id", "template_folder"):
            _need(isinstance(fabric.get(key), str) and fabric[key] != "", f"{p}: fabric.{key} is missing")
        _need(fabric["template_folder"].startswith("Projects/") and ".." not in fabric["template_folder"],
              f"{p}: fabric.template_folder must be under Projects/")
        _need("files" not in self.data, f"{p}: 'files' was renamed to 'deploy_rules'")

        pipelines = self.data.get("pipelines")
        _need(isinstance(pipelines, dict) and len(pipelines) > 0, f"{p}: pipelines is missing")
        for name, pipe in pipelines.items():
            _need(isinstance(pipe, dict), f"{p}: pipelines.{name} must be a mapping")
            # gitops-run.sh always runs stage 06 first; stage 09 is optional.
            _need(pipe.get("stages") in ([], ["06"], ["06", "09"]),
                  f"{p}: pipelines.{name}.stages must be [], ['06'] or ['06', '09']")
            if "09" in pipe["stages"]:
                _need(pipe.get("deploy_scope") in ("impacted", "all"),
                      f"{p}: pipelines.{name}.deploy_scope must be impacted or all")

        ids = set()
        models = self.data.get("models") or []
        _need(isinstance(models, list), f"{p}: models must be a list")
        for model in models:
            self._check_model(model, pipelines)
            _need(model["id"] not in ids, f"{p}: id {model['id']} is used twice")
            ids.add(model["id"])
        rules = self.data.get("deploy_rules") or []
        _need(isinstance(rules, list), f"{p}: deploy_rules must be a list")
        for rule in rules:
            _need(isinstance(rule, dict), f"{p}: each deploy_rules entry must be a mapping")
            _need(isinstance(rule.get("id"), str) and _ID_RE.fullmatch(rule["id"]) is not None,
                  f"{p}: each deploy_rules entry needs an id such as fabric.name")
            _need(rule["id"] not in ids, f"{p}: id {rule['id']} is used twice")
            ids.add(rule["id"])
            pattern = rule.get("pattern")
            _need(isinstance(pattern, str) and pattern.startswith(fabric["template_folder"] + "/")
                  and _DEFN_PATTERN_RE.fullmatch(pattern[len(fabric["template_folder"]) + 1:]) is not None,
                  f"{p}: deploy_rules {rule['id']}: pattern must match DEFN-*.j2 files in the template folder")
            _need(rule.get("pipeline") in pipelines, f"{p}: deploy_rules {rule['id']}: pipeline is not defined")
        secrets = self.data.get("secrets") or []
        _need(isinstance(secrets, list), f"{p}: secrets must be a list")
        for secret in secrets:
            _need(isinstance(secret, dict), f"{p}: each secrets entry must be a mapping")
            self._check_source(secret, "secrets")

    def _check_source(self, source, where):
        _need(isinstance(source.get("file"), str) and _DEFN_FILE_RE.fullmatch(source["file"]) is not None,
              f"{self.path}: {where}.file must be a DEFN-*.j2 file name in the template folder")
        _need(isinstance(source.get("select"), str) and _SELECT_RE.fullmatch(source["select"]) is not None,
              f"{self.path}: {where}.select is not a valid expression")

    def _check_model(self, model, pipelines):
        p = self.path
        _need(isinstance(model, dict), f"{p}: each model must be a mapping")
        mid = model.get("id")
        _need(isinstance(mid, str) and _ID_RE.fullmatch(mid) is not None, f"{p}: model id must look like fabric.name")
        for key in ("title", "file", "block", "shape", "pipeline"):
            _need(isinstance(model.get(key), str) and model[key] != "", f"{p}: {mid}.{key} is missing")
        folder = self.data["fabric"]["template_folder"] + "/"
        _need(model["file"].startswith(folder) and _DEFN_FILE_RE.fullmatch(model["file"][len(folder):]) is not None,
              f"{p}: {mid}.file must be a DEFN-*.j2 data file in the fabric template folder")
        _need(model["shape"] in SHAPES, f"{p}: {mid}.shape must be one of {', '.join(SHAPES)}")
        _need(model["pipeline"] in pipelines, f"{p}: {mid}.pipeline is not defined")
        fields = model.get("fields")
        _need(isinstance(fields, dict) and len(fields) > 0, f"{p}: {mid}.fields is missing")
        if model["shape"] in ("device_records", "records", "mapping_list"):
            _need(model.get("key") in fields, f"{p}: {mid}.key must be one of its fields")
        if model["shape"] == "mapping_list":
            _need(len(fields) == 2, f"{p}: {mid}: a mapping_list model has a key field and one list field")
        if model["shape"] == "scalar":
            _need(list(fields) == ["value"], f"{p}: {mid}: a scalar model has one field named value")
        for name, spec in fields.items():
            _need(isinstance(spec, dict), f"{p}: {mid}.fields.{name} must be a mapping")
            _need(spec.get("type") in FIELD_TYPES, f"{p}: {mid}.fields.{name}.type must be one of {', '.join(FIELD_TYPES)}")
            if spec["type"] == "enum":
                _need(isinstance(spec.get("values"), list) and len(spec["values"]) > 0,
                      f"{p}: {mid}.fields.{name}.values is missing")
            if spec["type"] == "choice":
                _need(isinstance(spec.get("source"), dict), f"{p}: {mid}.fields.{name}.source is missing")
                self._check_source(spec["source"], f"{mid}.fields.{name}.source")
            for v in spec.get("validators") or []:
                _need(v in FIELD_VALIDATORS, f"{p}: {mid}.fields.{name}: unknown validator {v}")
        for v in model.get("validators") or []:
            _need(v in MODEL_VALIDATORS, f"{p}: {mid}: unknown validator {v}")
        for rule in model.get("derived") or []:
            _need(isinstance(rule, dict) and rule.get("rule") == "keys" and isinstance(rule.get("block"), str),
                  f"{p}: {mid}.derived entries need block and rule: keys")
        if "devices_from_parent" in model:
            _need(isinstance(model["devices_from_parent"], bool) and model["shape"] == "device_records",
                  f"{p}: {mid}.devices_from_parent is true/false and only for device_records models")
        label = model.get("label")
        if label is not None:
            try:
                names = {f for _, f, _, _ in string.Formatter().parse(label) if f}
            except ValueError:
                raise ModelError(f"{p}: {mid}.label is not a valid format") from None
            _need(names <= set(fields) | {"parent"}, f"{p}: {mid}.label uses unknown names")

    # -- lookups -------------------------------------------------------------

    @property
    def fabric(self):
        return self.data["fabric"]

    @property
    def folder(self):
        return self.fabric["template_folder"]

    @property
    def models(self):
        return self.data.get("models") or []

    @property
    def deploy_rules(self):
        return self.data.get("deploy_rules") or []

    @property
    def pipelines(self):
        return self.data["pipelines"]

    def file_path(self, name):
        _need(_FILE_NAME_RE.fullmatch(name or "") is not None, f"bad file name {name!r}")
        return f"{self.folder}/{name}"

    def unit_ids(self):
        return [m["id"] for m in self.models] + [r["id"] for r in self.deploy_rules]

    def model_config(self, model_id):
        for model in self.models:
            if model["id"] == model_id:
                return model
        raise ModelError(f"{model_id} is not a model in {self.path}")

    def model_for_path(self, path):
        for model in self.models:
            if model["file"] == path:
                return model
        raise ModelError(f"{path} is not a registered model in {self.path}")

    def unit_for_path(self, path):
        """Return (unit id, pipeline name) for a DEFN file path, or None for any other file."""
        for model in self.models:
            if model["file"] == path:
                return model["id"], model["pipeline"]
        for rule in self.deploy_rules:
            if fnmatch.fnmatchcase(path, rule["pattern"]):
                return rule["id"], rule["pipeline"]
        return None

    def secret_values(self, read):
        """Every value marked secret: the secrets list and secret model fields."""
        values = set()
        for secret in self.data.get("secrets") or []:
            try:
                doc = Document(read(self.file_path(secret["file"])), secret["file"])
                values.update(str(v) for v in select(doc, secret["select"]) if v not in (None, ""))
            except (ModelError, OSError, KeyError):
                continue
        for cfg in self.models:
            names = [n for n, spec in cfg["fields"].items() if spec.get("secret")]
            if not names:
                continue
            try:
                model = Model(self, cfg, read)
                for rec in model.records():
                    values.update(str(rec.values[n]) for n in names if rec.values.get(n) not in (None, ""))
            except (ModelError, OSError, KeyError):
                continue
        return values


def mask(text, secrets):
    """Replace every secret value in text with ********."""
    for value in sorted(secrets, key=len, reverse=True):
        if value:
            text = text.replace(value, MASK)
    return text


# --------------------------------------------------------------------------
# Records view of a model
# --------------------------------------------------------------------------

class Record:
    def __init__(self, parent, key, values, path):
        self.parent = parent
        self.key = key
        self.values = values
        self.path = path
        self.label = ""

    @property
    def rid(self):
        return [self.parent, self.key]


class Model:
    """One registered model: its records, the allowed values and the edits."""

    def __init__(self, registry, cfg, read):
        self.registry = registry
        self.cfg = cfg
        self.id = cfg["id"]
        self.file = cfg["file"]
        self.block = cfg["block"]
        self.shape = cfg["shape"]
        self.key = cfg.get("key")
        self.fields = cfg["fields"]
        self.read = read
        self.doc = Document(read(self.file), self.file)
        _need(self.doc.has(self.block), f"{self.file}: no {{% set {self.block} %}} block")
        self.original = self.doc.text
        self._sources = {}
        self.changes = []

    # -- reading -------------------------------------------------------------

    def _source_doc(self, name):
        if name not in self._sources:
            path = self.registry.file_path(name)
            self._sources[name] = self.doc if path == self.file else Document(self.read(path), name)
        return self._sources[name]

    def records(self):
        value = self.doc.value(self.block)
        out = []
        if self.shape == "device_records":
            _need(isinstance(value, dict), f"{self.id}: {self.block} must be a dictionary")
            for parent, items in value.items():
                _need(isinstance(items, list), f"{self.id}: {parent} must hold a list")
                for i, rec in enumerate(items):
                    _need(isinstance(rec, dict), f"{self.id}: {parent} item {i + 1} must be a dictionary")
                    out.append(Record(parent, rec.get(self.key), rec, (parent, i)))
        elif self.shape == "records":
            _need(isinstance(value, list), f"{self.id}: {self.block} must be a list")
            for i, rec in enumerate(value):
                _need(isinstance(rec, dict), f"{self.id}: item {i + 1} must be a dictionary")
                out.append(Record(None, rec.get(self.key), rec, (i,)))
        elif self.shape == "mapping_list":
            _need(isinstance(value, dict), f"{self.id}: {self.block} must be a dictionary")
            other = self._list_field()
            for k, items in value.items():
                out.append(Record(None, k, {self.key: k, other: items}, (k,)))
        else:
            out.append(Record(None, "value", {"value": value}, ()))
        self._label(out)
        return out

    def _list_field(self):
        return [n for n in self.fields if n != self.key][0]

    def parents(self):
        if self.shape != "device_records":
            return []
        return list(self.doc.value(self.block))

    def short(self, parent):
        if parent is None:
            return ""
        shorts = [str(p).split(".")[0] for p in self.parents()]
        name = str(parent).split(".")[0]
        return name if shorts.count(name) == 1 else str(parent)

    def display(self, field, value):
        if self.fields.get(field, {}).get("secret"):
            return MASK
        if isinstance(value, bool):
            return field if value else f"no {field}"
        if isinstance(value, list):
            return ",".join(str(v) for v in value) or "-"
        if value is None or value == "":
            return "-"
        return str(value)

    def describe(self, field, value):
        """field and value for change summaries, for example 'portfast false'."""
        if isinstance(value, bool) and not self.fields.get(field, {}).get("secret"):
            return f"{field} {'true' if value else 'false'}"
        return f"{field} {self.display(field, value)}"

    def _label(self, records):
        fmt = self.cfg.get("label")
        for rec in records:
            names = {n: self.display(n, rec.values.get(n)) for n in self.fields}
            names["parent"] = self.short(rec.parent)
            if fmt:
                rec.label = fmt.format_map(names)
            else:
                parts = [names["parent"]] if rec.parent is not None else []
                rec.label = LABEL_SEP.join(parts + [names[n] for n in self.fields])
        seen = {}
        for rec in records:
            count = seen.get(rec.label, 0) + 1
            seen[rec.label] = count
            if count > 1:
                rec.label = f"{rec.label} #{count}"

    def options(self, field):
        spec = self.fields[field]
        if spec["type"] == "enum":
            return [str(v) for v in spec["values"]]
        if spec["type"] == "bool":
            return ["true", "false"]
        if spec["type"] == "choice":
            src = spec["source"]
            return [str(v) for v in _unique(select(self._source_doc(src["file"]), src["select"]))]
        return []

    def list_items(self, field, value):
        """The values of a multiple-choice field as a list."""
        if value in (None, ""):
            return []
        if isinstance(value, list):
            return [str(v) for v in value]
        join = self.fields[field].get("join")
        return [v for v in str(value).split(join)] if join else [str(value)]

    def change_list(self, field, value, adds, removes):
        """A multiple-choice value with adds added and removes removed, in the order of the field's options."""
        options = self.options(field)
        items = self.list_items(field, value)
        keep = [v for v in options if (v in items or v in adds) and v not in removes]
        keep += [v for v in items if v not in options and v not in removes]
        join = self.fields[field].get("join")
        return join.join(keep) if join else keep

    def find(self, rid):
        parent, key = rid
        for rec in self.records():
            if rec.parent == parent and rec.key == key:
                return rec
        raise ModelError(f"{self.id}: record {key} not found")

    # -- values --------------------------------------------------------------

    def coerce(self, field, chosen, typed):
        """Turn a prompt answer into a stored value. Returns None for no answer."""
        spec = self.fields[field]
        chosen = [c for c in (chosen or []) if c not in (None, "")]
        typed = (typed or "").strip()
        kind = spec["type"]
        if kind == "choice":
            items = chosen or [v.strip() for v in typed.split(",") if v.strip()]
            if not items:
                return None
            if not spec.get("multiple"):
                _need(len(items) == 1, f"{field}: choose one value")
                return items[0]
            return spec["join"].join(items) if spec.get("join") else items
        _need(len(chosen) <= 1, f"{field}: choose one value")
        raw = chosen[0] if chosen else typed
        if raw == "":
            return None
        if kind == "bool":
            _need(raw in ("true", "false"), f"{field}: choose true or false")
            return raw == "true"
        if kind == "int":
            _need(re.fullmatch(r"-?\d{1,12}", raw) is not None, f"{field}: must be a whole number")
            return int(raw)
        return raw

    def field_errors(self, label, field, value):
        spec = self.fields[field]
        kind = spec["type"]
        if value is None or value == "" or value == []:
            return [f"{label}: {field} is required"] if spec.get("required") else []
        if kind == "bool":
            return [] if isinstance(value, bool) else [f"{label}: {field} must be true or false"]
        if kind == "int":
            if not isinstance(value, int) or isinstance(value, bool):
                return [f"{label}: {field} must be a whole number"]
            if ("min" in spec and value < spec["min"]) or ("max" in spec and value > spec["max"]):
                return [f"{label}: {field} is out of range"]
            return []
        if kind == "enum":
            if value in spec["values"]:
                return []
            return [f"{label}: {field} must be one of {', '.join(map(str, spec['values']))}"]
        if kind == "choice":
            if spec.get("join") and isinstance(value, str):
                items = value.split(spec["join"])
            else:
                items = value if isinstance(value, list) else [value]
            allowed = self.options(field)
            bad = [str(i) for i in items if str(i) not in allowed]
            if bad:
                return [f"{label}: {field} {', '.join(bad)} is not allowed (allowed: {', '.join(allowed)})"]
            return []
        if not isinstance(value, str):
            return [f"{label}: {field} must be text"]
        try:
            check_text(value, field)
        except ModelError as exc:
            return [f"{label}: {exc}"]
        limit = spec.get("max_length", 200)
        if len(value) > limit:
            return [f"{label}: {field} is longer than {limit} characters"]
        errors = []
        for name in spec.get("validators") or []:
            problem = FIELD_VALIDATORS[name](value)
            if problem:
                errors.append(f"{label}: {field} {problem}")
        return errors

    def validate(self):
        """Every problem in the current model, as a list of messages."""
        try:
            records = self.records()
        except ModelError as exc:
            return [str(exc)]
        errors = []
        keys = set()
        for rec in records:
            for field in self.fields:
                errors.extend(self.field_errors(rec.label, field, rec.values.get(field)))
            extra = set(rec.values) - set(self.fields)
            if extra:
                errors.append(f"{rec.label}: unknown fields {', '.join(sorted(map(str, extra)))}")
            if self.shape in ("device_records", "records"):
                ident = (rec.parent, rec.key)
                if ident in keys:
                    errors.append(f"{rec.label}: {self.key} {rec.key} is used twice")
                keys.add(ident)
        for name in self.cfg.get("validators") or []:
            errors.extend(MODEL_VALIDATORS[name](self))
        for rule in self.cfg.get("derived") or []:
            try:
                derived = self.doc.value(rule["block"])
            except ModelError as exc:
                errors.append(str(exc))
                continue
            if derived != list(self.doc.value(self.block)):
                errors.append(f"{rule['block']} must list exactly the keys of {self.block}")
        return errors

    # -- edits ---------------------------------------------------------------

    def _sync_derived(self):
        for rule in self.cfg.get("derived") or []:
            self.doc.set_list(rule["block"], (), list(self.doc.value(self.block)))

    def _guarded(self, change, summary):
        """Apply change; undo it if it fails or adds a validation problem."""
        before_text = self.doc.text
        before = set(self.validate())
        try:
            change()
            self._sync_derived()
        except ModelError:
            self.doc.load(before_text)
            raise
        new = [e for e in self.validate() if e not in before]
        if new:
            self.doc.load(before_text)
            raise ModelError("; ".join(new))
        self.changes.append(summary)

    def _name(self, rec):
        return f"{self.short(rec.parent)} {rec.key}" if rec.parent is not None else str(rec.key)

    def update(self, rids, values):
        """Set fields (values: {field: stored value}) on the records rids."""
        _need(bool(rids), "choose at least one record")
        values = {f: v for f, v in values.items() if v is not None}
        _need(bool(values), "no new values were given")
        for field in values:
            _need(field in self.fields, f"unknown field {field}")
        rids = [list(r) for r in rids]
        records = [self.find(tuple(r)) for r in rids]
        olds = [", ".join(self.describe(f, r.values.get(f)) for f in values) for r in records]
        new = ", ".join(self.describe(f, v) for f, v in values.items())
        summary = "; ".join(f"update {self._name(r)}: {old} -> {new}" for r, old in zip(records, olds))

        def change():
            for rid in rids:
                for field, value in values.items():
                    rec = self.find(tuple(rid))
                    if self.shape == "mapping_list":
                        _need(field != self.key, f"{self.key} cannot be changed; remove the record and add it again")
                        self.doc.set_list(self.block, rec.path, value if isinstance(value, list) else [value])
                    elif self.shape == "scalar":
                        self.doc.replace(self.block, (), value)
                    elif field in rec.values:
                        self.doc.replace(self.block, rec.path + (field,), value)
                    else:
                        self.doc.append(self.block, rec.path, value, key=field)
                    if field == self.key:
                        rid[1] = value

        self._guarded(change, summary)

    def add(self, parent, values):
        """Add a record (values: {field: stored value}) under parent."""
        _need(self.shape in ("device_records", "records", "mapping_list"), f"{self.id}: records cannot be added")
        record = {f: values[f] for f in self.fields if values.get(f) is not None}
        _need(record.get(self.key) not in (None, ""), f"{self.key} is required")
        if self.shape == "device_records":
            _need(parent in self.parents(), f"choose a {self.cfg.get('parent_label', 'parent').lower()}")

        def change():
            if self.shape == "device_records":
                self.doc.append(self.block, (parent,), record)
            elif self.shape == "records":
                self.doc.append(self.block, (), record)
            else:
                items = record.get(self._list_field()) or []
                self.doc.append(self.block, (), items if isinstance(items, list) else [items], key=record[self.key])

        where = f"{self.short(parent)} " if parent else ""
        details = ", ".join(self.describe(f, v) for f, v in record.items() if f != self.key)
        self._guarded(change, f"add {where}{record[self.key]}: {details}")

    def remove(self, rids):
        """Remove the records rids."""
        _need(bool(rids), "choose at least one record")
        _need(self.shape != "scalar", f"{self.id}: the value cannot be removed")
        records = [self.find(tuple(r)) for r in rids]

        def change():
            for rid in rids:
                self.doc.remove(self.block, self.find(tuple(rid)).path)

        self._guarded(change, "remove " + ", ".join(self._name(r) for r in records))

    # -- output --------------------------------------------------------------

    def table(self, secrets=()):
        """A Markdown table of the records, grouped by parent."""
        cols = list(self.fields)
        groups = {}
        for rec in self.records():
            groups.setdefault(rec.parent, []).append(rec)
        lines = []
        for parent, recs in groups.items():
            if parent is not None:
                lines += [f"**{parent}**", ""]
            lines.append("| " + " | ".join(cols) + " |")
            lines.append("|" + "---|" * len(cols))
            for rec in recs:
                lines.append("| " + " | ".join(self.display(c, rec.values.get(c)) for c in cols) + " |")
            lines.append("")
        return mask("\n".join(lines), secrets)

    def diff(self, secrets=()):
        text = "".join(difflib.unified_diff(
            self.original.splitlines(True), self.doc.text.splitlines(True),
            f"a/{self.file}", f"b/{self.file}", n=1))
        return mask(text, secrets)

    def impacted_devices(self):
        """The devices a change affects, or None when every target must be deployed.

        Known only for device_records models with devices_from_parent: true, whose
        parents are device hostnames (for example the leaves of DEFN_CLIENT_PORTS).
        """
        if not self.cfg.get("devices_from_parent") or self.shape != "device_records":
            return None
        old = Document(self.original, self.file).value(self.block)
        new = self.doc.value(self.block)
        return [p for p in _unique(list(old) + list(new)) if old.get(p) != new.get(p)]


def validate_registry_models(registry, read):
    """Check every model of a registry: returns {model id: [errors]}."""
    result = {}
    for cfg in registry.models:
        try:
            result[cfg["id"]] = Model(registry, cfg, read).validate()
        except (ModelError, OSError) as exc:
            result[cfg["id"]] = [str(exc)]
    return result


# --------------------------------------------------------------------------
# Pull request block: which models changed and when to deploy them
# --------------------------------------------------------------------------

def render_gitops_block(models, implement_at, timezone, requested_by, devices=None):
    """The machine-readable block the editor puts in a pull request body.

    devices lists the device hostnames the change affects; None means every target.
    """
    _need(bool(models) and all(_ID_RE.fullmatch(m) for m in models), "bad model ids")
    _need(implement_at == "on-merge" or _SCHEDULE_TIME_RE.fullmatch(implement_at or "") is not None,
          "implement_at must be on-merge or YYYY-MM-DDTHH:MM:00Z")
    check_text(timezone, "timezone")
    check_text(requested_by, "requested_by")
    lines = ["<!-- gitops",
             f"models: [{', '.join(models)}]",
             f"implement_at: '{implement_at}'",
             f"timezone: {timezone}",
             f"requested_by: {requested_by}"]
    if devices is not None:
        _need(all(_HOST_RE.fullmatch(d) for d in devices), "bad device hostname")
        lines.append(f"devices: [{', '.join(devices)}]")
    return "\n".join(lines + ["-->"])


def _schedule_text(value):
    """implement_at as text. YAML reads an unquoted time as a datetime; accept that too."""
    if isinstance(value, datetime.datetime):
        if value.tzinfo is not None:
            value = value.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")
    return value


def parse_gitops_block(body):
    """Read the gitops block from a pull request body. None if there is none."""
    match = _BLOCK_RE.search(body or "")
    if not match:
        return None
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        raise ModelError("the gitops block is not valid YAML") from None
    _need(isinstance(data, dict), "the gitops block must be a mapping")
    models = data.get("models")
    _need(isinstance(models, list) and len(models) > 0
          and all(isinstance(m, str) and _ID_RE.fullmatch(m) for m in models),
          "gitops block: models must list model ids")
    when = _schedule_text(data.get("implement_at"))
    _need(isinstance(when, str) and (when == "on-merge" or _SCHEDULE_TIME_RE.fullmatch(when) is not None),
          "gitops block: implement_at must be on-merge or YYYY-MM-DDTHH:MM:00Z")
    devices = data.get("devices")
    _need(devices is None or (isinstance(devices, list)
                              and all(isinstance(d, str) and _HOST_RE.fullmatch(d) for d in devices)),
          "gitops block: devices must list device hostnames")
    return {"models": models, "implement_at": when,
            "timezone": str(data.get("timezone") or "UTC"),
            "requested_by": str(data.get("requested_by") or ""),
            "devices": devices}


# --------------------------------------------------------------------------
# Editor steps (called by the Cisco Workflows GitOps Model Editor)
# --------------------------------------------------------------------------
# The editor keeps its state in one JSON value. Each step takes that state and
# the operator's answers, and returns the new state and what the next prompt shows.

def _b64(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _unb64(data):
    return base64.b64decode(data.encode("ascii"), validate=True).decode("utf-8")


def as_list(value):
    """A prompt answer as a list: it may arrive as a list, JSON text or plain text."""
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value]
    text = str(value).strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
        except ValueError:
            try:  # some prompt answers may arrive as a Python list, with single quotes
                parsed = ast.literal_eval(text)
            except (ValueError, SyntaxError):
                parsed = None
        if isinstance(parsed, list):
            return [str(v) for v in parsed]
    return [text]


def _model_from_state(state):
    files = {p: _unb64(t) for p, t in state["files"].items()}
    original = files[state["file"]]
    files[state["file"]] = _unb64(state["text"])
    registry = Registry(_unb64(state["registry"]), state["registry_path"])

    def read(path):
        _need(path in files, f"{path} was not loaded")
        return files[path]

    model = Model(registry, registry.model_config(state["model_id"]), read)
    model.original = original
    model.changes = list(state.get("changes", []))
    return registry, model


def _save(state, model):
    state["text"] = _b64(model.doc.text)
    state["changes"] = model.changes
    return state


def _secrets(registry, model):
    def read(path):
        return model.doc.text if path == model.file else model.read(path)
    return registry.secret_values(read)


def editor_needed_files(registry_text, registry_path, model_path):
    """The repository files the editor must read for model_path (model file first)."""
    registry = Registry(registry_text, registry_path)
    cfg = registry.model_for_path(model_path)
    paths = [cfg["file"]]
    for spec in cfg["fields"].values():
        if spec["type"] == "choice":
            paths.append(registry.file_path(spec["source"]["file"]))
    for secret in registry.data.get("secrets") or []:
        paths.append(registry.file_path(secret["file"]))
    return _unique(paths)


def editor_start(registry_text, registry_path, model_path, files, base_sha):
    """Start an editing session. files: {path: text} for editor_needed_files()."""
    registry = Registry(registry_text, registry_path)
    cfg = registry.model_for_path(model_path)
    _need(_SHA_RE.fullmatch(base_sha or "") is not None, "base_sha must be a 40-character SHA")
    _need(cfg["file"] in files, f"{cfg['file']} was not loaded")
    state = {
        "v": 1,
        "registry_path": registry_path,
        "registry": _b64(registry_text),
        "model_id": cfg["id"],
        "file": cfg["file"],
        "base_sha": base_sha,
        "files": {p: _b64(t) for p, t in files.items()},
        "text": _b64(files[cfg["file"]]),
        "changes": [],
        "error": "",
        "pending": None,
    }
    _model_from_state(state)
    return state


def editor_view(state):
    """What the "Choose Change" prompt shows."""
    registry, model = _model_from_state(state)
    secrets = _secrets(registry, model)
    body = [f"**Model:** {model.cfg['title']} (`{model.file}`)", ""]
    if state.get("error"):
        body += [f"**Not applied:** {mask(state['error'], secrets)}", ""]
    if model.changes:
        body += ["**Pending changes:**", ""] + [f"- {mask(c, secrets)}" for c in model.changes] + [""]
    body.append(model.table(secrets))
    return {
        "title": f"GitOps Model Editor: {model.cfg['title']}",
        "records": [r.label for r in model.records()],
        "actions": list(ACTIONS),
        "fields": list(model.fields),
        "parents": model.parents(),
        "body": "\n".join(body),
    }


def editor_choose(state, records, action, fields, parent):
    """Handle the "Choose Change" answer. Returns (state, next): next is ask, loop, review or cancel."""
    state = copy.deepcopy(state)
    state["error"] = ""
    state["pending"] = None
    _, model = _model_from_state(state)
    labels = {r.label: r.rid for r in model.records()}
    act = ACTIONS.get((as_list(action) or [""])[0])
    parent = (as_list(parent) or [None])[0]
    try:
        _need(act is not None, "choose an action")
        if act in ("review", "cancel"):
            return state, act
        rids = []
        for label in as_list(records):
            _need(label in labels, f"{label} is no longer in the model")
            rids.append(labels[label])
        if act == "remove":
            model.remove(rids)
            return _save(state, model), "loop"
        if act == "update":
            field_list = as_list(fields)
            _need(bool(rids), "choose the records to update")
            _need(bool(field_list), "choose the fields to update")
            for field in field_list:
                _need(field in model.fields, f"unknown field {field}")
            queue = _unique(field_list)
        else:
            if model.shape == "device_records":
                _need(parent in model.parents(), f"choose a {model.cfg.get('parent_label', 'parent').lower()}")
            queue = list(model.fields)
        state["pending"] = {"action": act, "records": rids, "parent": parent, "queue": queue, "values": {}}
        return state, "ask"
    except ModelError as exc:
        state["error"] = str(exc)
        return state, "loop"


def editor_ask(state):
    """What the "Set Field" prompt shows for the next field in the queue.

    Every field of a Cisco Workflows prompt must be filled in, so a field is asked with
    a list (kind "choose") or a text box (kind "type"), never both; "-" means no value.
    """
    registry, model = _model_from_state(state)
    secrets = _secrets(registry, model)
    pending = state["pending"]
    field = pending["queue"][0]
    spec = model.fields[field]
    values = model.options(field)
    many = spec["type"] == "choice" and bool(spec.get("multiple"))
    kind = ("choose" if many else "choose_one") if values else "type"
    verb = "Choose" if values else "Type"
    options = list(values)
    if many and values and pending["action"] == "update":
        # "add v" and "remove v" change each record's own list instead of replacing it.
        lists = [set(model.list_items(field, model.find(tuple(rid)).values.get(field))) for rid in pending["records"]]
        on_all, on_any = set.intersection(*lists), set.union(*lists)
        options += [ADD + v for v in values if v not in on_all] + [REMOVE + v for v in values if v in on_any]
    lines = [f"**Field:** {field}", ""]
    if spec.get("help"):
        lines += [spec["help"], ""]
    if pending["action"] == "update":
        lines.append("**Current values:**")
        for rid in pending["records"]:
            rec = model.find(tuple(rid))
            lines.append(f"- {rec.label}: {model.display(field, rec.values.get(field))}")
        lines += ["", f"{verb} `{NONE}` to keep the current value."]
        if len(options) > len(values):
            lines += ["", f"Tick values to make them the whole new list, or tick `{ADD.strip()} …` and "
                          f"`{REMOVE.strip()} …` entries to change each record's own list. Do not mix the two."]
    else:
        where = f" on {pending['parent']}" if pending.get("parent") else ""
        lines.append(f"Adding a new record{where}.")
        if not spec.get("required"):
            lines.append(f"This field is optional: {verb.lower()} `{NONE}` to leave it empty.")
    if values:
        more = " You can choose more than one." if many else ""
        lines += ["", "Choose from the list." + more]
    else:
        lines += ["", "Type the value."]
    return {"title": f"Set {field}", "field": field, "options": options, "kind": kind,
            "body": mask("\n".join(lines), secrets)}


def editor_answer(state, chosen, typed):
    """Handle the "Set Field" answer. Returns (state, next): next is ask or loop."""
    state = copy.deepcopy(state)
    _, model = _model_from_state(state)
    pending = state["pending"]
    field = pending["queue"].pop(0)
    try:
        chosen = as_list(chosen)
        values = model.options(field)
        changes = [c for c in chosen if c not in values and c.startswith((ADD, REMOVE))]
        if changes:
            _need(len(changes) == len(chosen), f"{field}: tick values for a new list, or {ADD.strip()}/"
                                               f"{REMOVE.strip()} entries, not both")
            _need(pending["action"] == "update" and model.fields[field].get("multiple"),
                  f"{field}: {ADD.strip()} and {REMOVE.strip()} work only when you update a list")
            adds = [c[len(ADD):] for c in changes if c.startswith(ADD)]
            removes = [c[len(REMOVE):] for c in changes if c.startswith(REMOVE)]
            for item in adds + removes:
                _need(item in values, f"{field}: {item} is not one of the allowed values")
            value = {"add": adds, "remove": removes}
        else:
            value = model.coerce(field, chosen, typed)
        if pending["action"] == "add" and value is None and model.fields[field].get("required"):
            raise ModelError(f"{field} is required")
        pending["values"][field] = value
        if pending["queue"]:
            return state, "ask"
        if pending["action"] == "update":
            _update(model, pending["records"], pending["values"])
        else:
            model.add(pending.get("parent"), pending["values"])
        state["pending"] = None
        return _save(state, model), "loop"
    except ModelError as exc:
        state["error"] = str(exc)
        state["pending"] = None
        return state, "loop"


def _update(model, rids, values):
    """Apply an update. A list change ({"add": [...], "remove": [...]}) is worked out for each
    record from its own list; records it would leave as they are are skipped."""
    if not any(isinstance(v, dict) for v in values.values()):
        model.update(rids, values)
        return
    changed = 0
    for rid in rids:
        rec = model.find(tuple(rid))
        new = {f: (model.change_list(f, rec.values.get(f), v["add"], v["remove"]) if isinstance(v, dict) else v)
               for f, v in values.items()}
        if all(v is None or v == rec.values.get(f) for f, v in new.items()):
            continue
        model.update([rid], new)
        changed += 1
    _need(changed > 0, "these changes leave every chosen record as it is")


def _shorten(text, limit):
    """text cut to at most limit characters, at a word boundary, with "..." when cut."""
    if len(text) <= limit:
        return text
    cut = text[:limit - 3].rsplit(" ", 1)[0].rstrip(" :,;")
    return cut + "..."


def _json_inner(text):
    """text escaped for use inside a JSON string, without the surrounding quotes.

    The GitOps-GitHub sub-workflows put the title, description and commit message
    straight into a JSON request body, so quotes and new lines must already be escaped.
    """
    return json.dumps(text)[1:-1]


def editor_review(state, operator="", implement_at="on-merge", timezone="UTC", schedule="", now=None):
    """What the review prompt shows, and everything the branch, commit and pull request need."""
    registry, model = _model_from_state(state)
    secrets = _secrets(registry, model)
    summary = model.changes or ["no changes"]
    short = model.id.split(".", 1)[-1]
    subject = _shorten(f"gitops({short}): " + (summary[0] if len(summary) == 1 else f"{len(summary)} changes"), 72)
    devices = model.impacted_devices()
    message = "\n".join([subject, ""] + [f"- {c}" for c in summary]
                        + (["", f"Requested-by: {operator}"] if operator else []))
    when = schedule or ("as soon as it is merged" if implement_at == "on-merge" else implement_at)
    diff = model.diff(secrets)
    block = render_gitops_block([model.id], implement_at, timezone, operator or "unknown", devices)
    body = "\n".join(
        ["Change made with the Cisco Workflows GitOps Model Editor.", "",
         f"**Model:** `{model.id}` (`{model.file}`)", "", "**Changes:**", ""]
        + [f"- {c}" for c in summary]
        + ["", f"**Goes live:** {when}",
           f"**Devices:** {', '.join(devices) if devices else 'every target of the composite template'}",
           "", "```diff", diff.rstrip("\n"), "```", "", block])
    stamp = (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y%m%d-%H%M%S")
    who = re.sub(r"[^a-z0-9-]", "-", (operator or "operator").split("@")[0].lower()).strip("-")[:20] or "operator"
    review_body = "\n".join(
        [f"**Model:** {model.cfg['title']} (`{model.file}`)", "", "**Changes:**", ""]
        + [f"- {c}" for c in summary]
        + ["", f"**Goes live:** {when}",
           f"**Devices:** {', '.join(devices) if devices else 'every target'}",
           "", "```diff", diff.rstrip("\n") or "(no difference)", "```", "",
           "Choose **create pull request** to commit this change to a new branch and open a pull request."])
    return {
        "changed": model.doc.text != model.original,
        "model_id": model.id,
        "file": model.file,
        "base_sha": state["base_sha"],
        "summary": [mask(c, secrets) for c in summary],
        "diff": diff,
        "devices": devices,
        "content_b64": _b64(model.doc.text),
        "commit_message": mask(message, secrets),
        "pr_title": mask(subject, secrets),
        "pr_body": mask(body, secrets),
        "branch_name": f"gitops/{short.replace('_', '-')}/{stamp}-{who}",
        "review_body": mask(review_body, secrets),
    }


# --------------------------------------------------------------------------
# Cisco Workflows entry point
# --------------------------------------------------------------------------
# The "GitOps-ModelStep" sub-workflow runs this file in a Python activity and calls
# workflow_step() with the script arguments. Every value arrives as a script argument, never
# pasted into the script text, so operator input cannot change the code. The
# outputs are read back as these Python variables (arrays as JSON text):
WORKFLOW_OUTPUTS = ("state", "next_step", "editing", "input_kind", "title", "body", "records", "fields", "parents", "actions",
                    "options", "paths", "value", "field", "error", "changed", "content_b64",
                    "commit_message_json", "pr_title_json", "pr_body_json", "branch_name")
_ARRAY_OUTPUTS = ("records", "fields", "parents", "actions", "options", "paths")
# The answers offered by the review prompt.
DECISIONS = ("create pull request", "cancel")
# The "nothing" entry of the optional dropdowns.
NONE = "-"
# Entries that change a list field record by record instead of replacing it.
ADD = "add "
REMOVE = "remove "


def _clean_b64(data):
    """GitHub returns base64 with line breaks, and Cisco Workflows may pass them on as the
    two characters backslash and n. Drop both forms, then keep only base64 characters."""
    return re.sub(r"\\[nrt]|[^A-Za-z0-9+/=]", "", data or "")


def _github_status(status, path):
    """Explain a failed GitHub file read (status is the HTTP code, or empty when unknown)."""
    status = (status or "").strip()
    if status in ("", "200"):
        return
    if status == "404":
        raise ModelError(f"{path} was not found (GitHub answered 404). Check the Repository and Branch "
                         "inputs: the branch must hold this file, and the token must be allowed to read it.")
    if status in ("401", "403"):
        raise ModelError(f"GitHub refused to read {path} (HTTP {status}). Check the GitHub token in the "
                         "account key of the GitHub target.")
    raise ModelError(f"GitHub answered HTTP {status} for {path}")


def workflow_step(argv):
    """Run one editor step. argv: command, then the command's arguments (all text).

    next_step tells the workflow where to go: ok, choose, ask, loop, review,
    cancel, create or error. editing is "true" while the change loop goes on.
    """
    out = {name: "" for name in WORKFLOW_OUTPUTS}
    for name in _ARRAY_OUTPUTS:
        out[name] = "[]"
    out["next_step"] = "ok"
    args = list(argv) + [""] * 8
    command = args[0]

    def load_state(text):
        try:
            return json.loads(text)
        except ValueError:
            raise ModelError("the editor state is missing or damaged") from None

    try:
        if command == "inputs":
            repository, branch, model_path = (a.strip() for a in args[1:4])
            _need(_REPO_RE.fullmatch(repository) is not None, "Repository must look like owner/name")
            _need(_BRANCH_RE.fullmatch(branch) is not None, "Branch is not a valid branch name")
            _need(_MODEL_PATH_RE.fullmatch(model_path) is not None and ".." not in model_path,
                  "Model path must be a DEFN-*.j2 file under Projects/<fabric>/")
            out["value"] = registry_path_for(model_path)
        elif command == "needed":
            _github_status(args[4], args[2])
            registry_text = _unb64(_clean_b64(args[1]))
            out["paths"] = json.dumps(editor_needed_files(registry_text, args[2], args[3]))
        elif command == "collect":
            _github_status(args[4], args[2])
            files = json.loads(args[1]) if args[1].strip() else {}
            _need(isinstance(files, dict), "files must be a JSON object")
            files[args[2]] = _clean_b64(args[3])
            out["value"] = json.dumps(files)
        elif command == "start":
            registry_path, registry_b64, model_path, files_json, base_sha = args[1:6]
            files = {p: _unb64(_clean_b64(b)) for p, b in json.loads(files_json).items()}
            state = editor_start(_unb64(_clean_b64(registry_b64)), registry_path, model_path, files, base_sha)
            out["state"] = json.dumps(state)
            out["next_step"] = "choose"
        elif command == "view":
            view = editor_view(load_state(args[1]))
            # "-" comes first in every optional dropdown so that "nothing" can always be chosen.
            out.update(title=view["title"], body=view["body"], records=json.dumps([NONE] + view["records"]),
                       fields=json.dumps([NONE] + view["fields"]), parents=json.dumps([NONE] + view["parents"]),
                       actions=json.dumps(view["actions"]), next_step="choose")
        elif command == "choose":
            records, fields, parent = ([v for v in as_list(args[i]) if v != NONE] for i in (2, 4, 5))
            state, nxt = editor_choose(load_state(args[1]), records, args[3], fields, parent)
            out.update(state=json.dumps(state), next_step=nxt, error=state.get("error", ""))
        elif command == "ask":
            ask = editor_ask(load_state(args[1]))
            out.update(title=ask["title"], body=ask["body"], field=ask["field"], input_kind=ask["kind"],
                       options=json.dumps([NONE] + ask["options"]), next_step="answer")
        elif command == "answer":
            chosen = [c for c in as_list(args[2]) if c != NONE]
            typed = "" if args[3].strip() == NONE else args[3]
            state, nxt = editor_answer(load_state(args[1]), chosen, typed)
            out.update(state=json.dumps(state), next_step=nxt, error=state.get("error", ""))
        elif command == "review":
            review = editor_review(load_state(args[1]), args[2].strip(), args[3].strip() or "on-merge",
                                   args[4].strip() or "UTC", args[5].strip())
            out.update(changed="true" if review["changed"] else "false", content_b64=review["content_b64"],
                       commit_message_json=_json_inner(review["commit_message"]),
                       pr_title_json=_json_inner(review["pr_title"]), pr_body_json=_json_inner(review["pr_body"]),
                       branch_name=review["branch_name"], body=review["review_body"], value=review["file"],
                       next_step="decide")
        elif command == "decide":
            answer = (as_list(args[1]) or [""])[0].strip()
            out["next_step"] = "create" if answer == DECISIONS[0] else "cancel"
        else:
            raise ModelError(f"unknown command {command!r}")
    except (ModelError, ValueError, KeyError, TypeError) as exc:
        out["error"] = str(exc) or exc.__class__.__name__
        out["next_step"] = "error"
    out["editing"] = "true" if out["next_step"] in ("choose", "ask", "loop") else "false"
    return out


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def tree_reader(root):
    """A read(path) function for files under a repository root on disk."""
    root = os.path.abspath(root)

    def read(path):
        full = os.path.abspath(os.path.join(root, path))
        _need(full.startswith(root + os.sep), f"{path} is outside the repository")
        with open(full, encoding="utf-8") as handle:
            return handle.read(MAX_FILE_BYTES + 1)
    return read


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check a GitOps model registry and its models.")
    sub = parser.add_subparsers(dest="command", required=True)
    val = sub.add_parser("validate", help="check a registry and all its models")
    val.add_argument("--registry", required=True, help="for example Projects/BGP_EVPN/gitops.yml")
    val.add_argument("--repo", default=".", help="repository root (default: current folder)")
    args = parser.parse_args(argv)
    read = tree_reader(args.repo)
    try:
        registry = Registry(read(args.registry), args.registry)
        results = validate_registry_models(registry, read)
        secrets = registry.secret_values(read)
    except (ModelError, OSError) as exc:
        print(f"ERROR {exc}")
        return 1
    failed = False
    for model_id, errors in results.items():
        print(f"{'OK   ' if not errors else 'ERROR'} {model_id}")
        for error in errors:
            print(f"      {mask(error, secrets)}")
        failed = failed or bool(errors)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
