"""Checks of the generated Cisco Workflows files (scripts/build_workflows.py).

They stand in for an import into Cisco Workflows: every reference must point at
something that exists and has run, and every Python activity must run and leave
behind the variables Cisco Workflows reads back.
"""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FOLDER / "scripts"))
sys.path.insert(0, str(FOLDER / "workflow-templates"))

import build_workflows as bw  # noqa: E402

REF_RE = re.compile(r"\$(workflow|activity)\.([A-Za-z0-9_]+)\.([^$]+)\$")
ID_RE = re.compile(r"(definition_workflow|definition_activity|variable_workflow)_[0-9A-Za-z]{35}")
GITHUB_PLACEHOLDERS = {bw.GITHUB_TARGET, bw.GITHUB_KEY}
SERVER_PLACEHOLDERS = {bw.SERVER_TARGET, bw.SERVER_KEY, bw.SERVER_REMOTE}
BUILT = bw.build()


def flows(export):
    return [export["workflow"]] + [s["workflow"] for s in export["subworkflows"]]


def walk(actions, scope=()):
    """(activity, enclosing containers) in the order the workflow runs them."""
    for act in actions or []:
        yield act, scope
        inner = scope + (act["unique_name"],)
        yield from walk(act.get("blocks"), inner)
        yield from walk(act.get("actions"), inner)


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


class BuildTests(unittest.TestCase):
    def test_files_are_up_to_date(self):
        for name, text in BUILT.items():
            self.assertEqual((bw.TEMPLATES / name).read_text(encoding="utf-8"), text,
                             f"{name} is out of date: run python3 scripts/build_workflows.py")

    def test_ids_and_placeholders(self):
        for name, text in BUILT.items():
            export = json.loads(text)
            ids = [a["unique_name"] for f in flows(export) for a, _ in walk(f["actions"])]
            ids += [f["unique_name"] for f in flows(export)]
            ids += [v["unique_name"] for f in flows(export) for v in f["variables"]]
            self.assertEqual(len(ids), len(set(ids)), name)
            for uid in ids:
                self.assertRegex(uid, ID_RE, name)
                # The pattern of every real ID, and a time before a real ID made on 2026-12-18.
                self.assertRegex(uid[-35:], bw.ID_PATTERN, uid)
                self.assertTrue(bw.valid_id(uid[-35:]), uid)
                self.assertLess(int(uid[-35:-22], 36), int("030R3DLJ2C0PJ", 36), uid)
            found = set(re.findall(r"REPLACE_WITH_[A-Z_]+", text))
            expected = GITHUB_PLACEHOLDERS | (SERVER_PLACEHOLDERS if name == bw.DISPATCHER_FILE else set())
            self.assertEqual(found, expected, name)
            self.assertEqual(export["dependent_workflows"], [s["workflow"]["unique_name"] for s in export["subworkflows"]])

    def test_every_reference_resolves_and_has_run(self):
        for name, text in BUILT.items():
            export = json.loads(text)
            by_id = {f["unique_name"]: f for f in flows(export)}
            for flow in flows(export):
                variables = {v["unique_name"]: v["properties"]["scope"] for v in flow["variables"]}
                order = list(walk(flow["actions"]))
                position = {a["unique_name"]: (i, s) for i, (a, s) in enumerate(order)}
                acts = {a["unique_name"]: a for a, _ in order}
                for index, (act, scope) in enumerate(order):
                    where = f"{name} / {flow['name']} / {act['title']}"
                    for text_ in strings(act["properties"]):
                        for kind, target, rest in REF_RE.findall(text_):
                            if kind == "workflow":
                                self.assertEqual(target, flow["unique_name"], where)
                                scope_, _, uid = rest.partition(".")
                                if rest == "output.started_by":
                                    continue
                                self.assertEqual(variables.get(uid), scope_, f"{where}: {rest}")
                                continue
                            self.assertIn(target, acts, f"{where}: unknown activity")
                            source = acts[target]
                            if rest == "input.source_array[@]":
                                self.assertEqual(source["type"], "logic.for_each", where)
                                self.assertIn(target, scope, f"{where}: item used outside its loop")
                                continue
                            ref_index, ref_scope = position[target]
                            self.assertLess(ref_index, index, f"{where}: {source['title']} has not run yet")
                            self.assertEqual(scope[:len(ref_scope)], ref_scope,
                                             f"{where}: {source['title']} may not have run (it is inside a branch or loop)")
                            self.check_output(where, source, rest, by_id)

    def check_output(self, where, source, rest, by_id):
        props = source["properties"]
        parts = rest.split(".", 2)
        self.assertEqual(parts[0], "output", where)
        kind = source["type"]
        if kind == "python3.script":
            self.assertEqual(parts[1], "script_queries", where)
            self.assertIn(parts[2], [q["script_query_name"] for q in props["script_queries"]], where)
        elif kind == "task.prompt_request":
            self.assertEqual(parts[1], "prompt_response", where)
            self.assertIn(parts[2], [e["form_label"] for e in props["form_elements"]], where)
        elif kind == "corejava.jsonpathquery":
            self.assertEqual(parts[1], "jsonpath_queries", where)
            self.assertIn(parts[2], [q["jsonpath_query_name"] for q in props["jsonpath_queries"]], where)
        elif kind in ("web-service.http_request", "terminal.ssh_command"):
            self.assertIn(parts[1], ("response_body", "status_code"), where)
        elif kind == "workflow.sub_workflow":
            sub = by_id[props["workflow_id"]]
            outputs = {v["unique_name"] for v in sub["variables"] if v["properties"]["scope"] == "output"}
            self.assertIn(parts[1], outputs, where)
        else:
            self.fail(f"{where}: cannot read the output of a {kind}")

    def test_id_structure_matches_real_ids(self):
        # Real IDs: a 64-bit number in base 36 and a 128-bit number in base 62.
        for uid in ("030R3DLJ2C0PJ2pCLiAHW08AXpggTdvsraW", "02Q477VSB3QH92CqojOF0EoRKChX0gV9Uny"):
            self.assertTrue(bw.valid_id(uid), uid)
        self.assertTrue(bw.valid_id("030R3DLJ2C0PJ" + bw._base62(2**128 - 1, 22)))
        self.assertFalse(bw.valid_id("030R3DLJ2C0PJ" + bw._base62(2**128, 22)))
        # One of the IDs the tenant replaced on import: its tail is above 2^128.
        self.assertFalse(bw.valid_id("030QWLFH9WA1O7oJ0IwYm55a6x6SIgiwM2X"))
        # IDs that were valid before keep their value.
        self.assertTrue(bw.make_id("model-editor").startswith("030QWLTRNCJUC3FkZDmeDwsX"))

    def test_prompts_have_no_text_box_next_to_other_fields(self):
        # Every field of a Cisco Workflows prompt must be filled in (there is no optional
        # flag), so a text box is only ever the only field of its prompt.
        for text in BUILT.values():
            for flow in flows(json.loads(text)):
                for act, _ in walk(flow["actions"]):
                    elements = act["properties"].get("form_elements") or []
                    if any(e["form_element"] == "text" for e in elements):
                        self.assertEqual(len(elements), 1, act["title"])

    def test_no_categories(self):
        # An import creates or updates the categories it lists; tenants refuse that.
        for text in BUILT.values():
            export = json.loads(text)
            self.assertNotIn("categories", export)
            for flow in flows(export):
                self.assertEqual(flow["categories"], [], flow["name"])

    def test_sub_workflow_calls_set_every_input(self):
        for name, text in BUILT.items():
            export = json.loads(text)
            by_id = {f["unique_name"]: f for f in flows(export)}
            for flow in flows(export):
                for act, _ in walk(flow["actions"]):
                    if act["type"] != "workflow.sub_workflow":
                        continue
                    sub = by_id[act["properties"]["workflow_id"]]
                    inputs = {v["unique_name"] for v in sub["variables"] if v["properties"]["scope"] == "input"}
                    self.assertEqual(set(act["properties"]["input"]), inputs, f"{name} / {act['title']}")
                    self.assertEqual(act["properties"]["workflow_name"], sub["name"])

    def test_prompts_use_local_arrays_and_loops_use_variables(self):
        for text in BUILT.values():
            for flow in flows(json.loads(text)):
                arrays = {v["unique_name"] for v in flow["variables"] if v["properties"]["type"] == "datatype.array"}
                for act, _ in walk(flow["actions"]):
                    for element in act["properties"].get("form_elements", []):
                        if element["form_element"] == "select":
                            self.assertIn(element["form_source_array"].strip("$").split(".")[-1], arrays)
                    if act["type"] == "logic.for_each":
                        self.assertIn(act["properties"]["source_array"].strip("$").split(".")[-1], arrays)

    def test_python_activities_run_and_set_their_variables(self):
        samples = {
            "GitOps-ModelStep": (["inputs", "imanassypov/TECOPS-2599", "main", bw.DEFAULT_MODEL, "", ""],
                                 {"value": "Projects/BGP_EVPN/gitops.yml", "next_step": "ok"}),
            "GitOps-DispatchStep": (["inputs", "imanassypov/TECOPS-2599", bw.DEFAULT_RUNNER, "", "", "", ""],
                                    {"owner": "imanassypov", "next_step": "ok"}),
            "Build Schedule Prompt": (["view", "Europe/London", "", ""], {"next_step": "ask"}),
            "Check Schedule": (["resolve", "as soon as it is merged", "", "", ""], {"implement_at": "on-merge"}),
            "Read When": (["when", "as soon as it is merged"], {"implement_at": "on-merge", "next_step": "done"}),
            "Read Actions": (['["{\\"method\\": \\"DELETE\\", \\"path\\": \\"/repos/a/b/issues/1/labels/x\\"}"]'], {}),
            "Read Action": (['{"method": "POST", "path": "/repos/a/b/issues/1/labels", "body": "{}"}'],
                            {"method": "POST"}),
        }
        seen = set()
        for text in BUILT.values():
            for flow in flows(json.loads(text)):
                for act, _ in walk(flow["actions"]):
                    if act["type"] != "python3.script":
                        continue
                    key = flow["name"] if flow["name"] in samples else act["title"]
                    self.assertIn(key, samples, act["title"])
                    seen.add(key)
                    args, expected = samples[key]
                    props = act["properties"]
                    self.assertEqual(len(props["script_arguments"]), len(args), act["title"])
                    values = self.run_script(props["script"], ["=" + a for a in args],
                                             [q["script_query_name"] for q in props["script_queries"]])
                    for query in props["script_queries"]:
                        value = values[query["script_query_name"]]
                        self.assertIsInstance(value, list if query["script_query_type"] == "array" else str,
                                              f"{act['title']}: {query['script_query_name']}")
                    for key_, value in expected.items():
                        self.assertEqual(values[key_], value, act["title"])
        self.assertEqual(seen, set(samples))

    @staticmethod
    def run_script(script, argv, names):
        harness = ("import json, runpy, sys\n"
                   "names = json.loads(sys.argv.pop(1))\n"
                   "g = runpy.run_path(sys.argv[0], run_name='__main__')\n"
                   "print(json.dumps({n: g[n] for n in names}))\n")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "activity.py"
            path.write_text(script, encoding="utf-8")
            result = subprocess.run([sys.executable, "-c", harness.replace("sys.argv[0]", repr(str(path))),
                                     json.dumps(names), *argv],
                                    capture_output=True, text=True, timeout=60, cwd=tmp)
        if result.returncode:
            raise AssertionError(result.stderr)
        return json.loads(result.stdout)


class PrepareImportTests(unittest.TestCase):
    GH_TARGET = "definition_target_" + "A" * 35
    GH_KEY = "definition_runtime_user_" + "B" * 35
    SRV_TARGET = "definition_target_" + "D" * 35
    SRV_KEY = "definition_runtime_user_" + "E" * 35
    REMOTE = "C" * 35

    def client(self, gh_key_type="runtime_user.web-service_bearer_credentials", host="api.github.com"):
        replies = {
            "targets": [{"unique_name": self.GH_TARGET, "name": "GitHub TECOPS-2599", "type": "web-service.endpoint"},
                        {"unique_name": self.SRV_TARGET, "name": "TECOPS Script Server",
                         "type": "terminal.unix_linux_endpoint"}],
            # This API returns a target's default account key without its prefix.
            f"targets/{self.GH_TARGET}": {"properties": {"default_runtime_user_id": self.GH_KEY[24:], "host": host,
                                                          "protocol": "https"}},
            f"targets/{self.SRV_TARGET}": {"properties": {"default_runtime_user_id": self.SRV_KEY,
                                                           "ao_remote_id": self.REMOTE}},
            # Here the default key above matches the key's bare id field, not its unique_name.
            "runtime_users": [{"unique_name": self.GH_KEY, "id": self.GH_KEY[24:], "name": "github-gitops",
                               "type": gh_key_type},
                              {"unique_name": self.SRV_KEY, "name": "script-server-dcloud",
                               "type": "runtime_user.terminal_key_credentials"}],
        }
        return type("FakeClient", (), {"get": lambda _self, resource: replies[resource]})()

    def test_fills_the_placeholders_and_tenant_names(self):
        import prepare_import as pi
        ids, names = pi.discover(self.client(), "GitHub TECOPS-2599", "TECOPS Script Server")
        with tempfile.TemporaryDirectory() as tmp:
            out = pi.render(ids, names, Path(tmp) / "out")
            for name in (bw.EDITOR_FILE, bw.DISPATCHER_FILE):
                text = (out / name).read_text()
                self.assertNotIn("REPLACE_WITH_", text)
                self.assertIn(self.GH_KEY, text)
            editor = json.loads((out / bw.EDITOR_FILE).read_text())
            self.assertEqual(editor["targets"][self.GH_TARGET]["name"], "GitHub TECOPS-2599")
            self.assertEqual(editor["runtime_users"][self.GH_KEY]["properties"]["display_name"], "github-gitops")
            self.assertEqual(editor["runtime_users"][self.GH_KEY]["properties"]["bearer_token"], "*****")
            self.assertNotIn(self.SRV_TARGET, (out / bw.EDITOR_FILE).read_text())
            self.assertIn(self.REMOTE, (out / bw.DISPATCHER_FILE).read_text())
            runtime = editor["targets"][self.GH_TARGET]["properties"]["default_runtime_user_id"]
            self.assertEqual(runtime, self.GH_KEY)  # written with its prefix, as in every export

    def test_editor_only_needs_no_script_server(self):
        import prepare_import as pi
        ids, names = pi.discover(self.client(), "GitHub TECOPS-2599")
        with tempfile.TemporaryDirectory() as tmp:
            out = pi.render(ids, names, Path(tmp) / "out", (bw.EDITOR_FILE,))
            self.assertEqual(sorted(p.name for p in out.iterdir()), [bw.EDITOR_FILE])
            (out / bw.EDITOR_FILE).write_text("old")
            pi.render(ids, names, out, (bw.EDITOR_FILE,))  # a second run replaces the file
            self.assertIn(self.GH_KEY, (out / bw.EDITOR_FILE).read_text())
            with self.assertRaises(pi.SetupError):  # the Dispatcher still needs the Script Server IDs
                pi.render(ids, names, Path(tmp) / "both")

    def test_refuses_wrong_targets_and_folders(self):
        import prepare_import as pi
        for client, target in ((self.client(), "GITHUB"),
                               (self.client(gh_key_type="runtime_user.terminal_key_credentials"), "GitHub TECOPS-2599"),
                               (self.client(host="github.example.com"), "GitHub TECOPS-2599"),
                               (self.client(), "TECOPS Script Server")):
            with self.assertRaises(pi.SetupError, msg=target):
                pi.discover(client, target)
        with self.assertRaisesRegex(pi.SetupError, "not 'runtime_user.terminal_key_credentials'"):
            pi.discover(self.client(gh_key_type="runtime_user.terminal_key_credentials"), "GitHub TECOPS-2599")
        with self.assertRaisesRegex(pi.SetupError, "is not among the 1 account keys"):
            pi._key([{"unique_name": self.SRV_KEY, "id": "x"}], self.GH_KEY, "GitHub TECOPS-2599",
                    "runtime_user.web-service_bearer_credentials")
        with self.assertRaisesRegex(pi.SetupError, "default account key of target 'GitHub TECOPS-2599'.*'x-1'"):
            pi._id("x-1", "definition_runtime_user_", "default account key of target 'GitHub TECOPS-2599'")
        self.assertEqual(pi.check_output(pi.IMPORT_FOLDER), pi.IMPORT_FOLDER.resolve())
        with self.assertRaises(pi.SetupError):
            pi.render({}, {}, FOLDER / "out")
        with self.assertRaises(pi.SetupError):
            pi.render({}, {}, bw.TEMPLATES)
        with self.assertRaises(pi.SetupError):  # anywhere in the repository, not just under Support/
            pi.render({}, {}, FOLDER.parents[3] / "Projects" / "out")

    def test_diagnose_reports_missing_ids_and_saves_an_export(self):
        import prepare_import as pi
        export = {"workflow": {"name": "GitHub sample"}, "categories": {}}
        replies = {
            "categories": [{"unique_name": "category_" + "G" * 35, "id": "x", "name": "GITHUB UTILITIES"}],
            f"variable_types/{bw.ARRAY_SCHEMA}": {"id": "y", "unique_name": bw.ARRAY_SCHEMA, "name": "array"},
            "targets": [], "runtime_users": [],
            "workflows": [{"id": "w1", "unique_name": "definition_workflow_" + "W" * 35, "name": "GitHub sample"}],
            "/exchange/v1/workflows/export?workflow_id=w1": export,
        }
        editor = json.loads(BUILT[bw.EDITOR_FILE])["workflow"]["unique_name"]
        replies[f"workflows/{editor}"] = {"name": "GitOps-ModelEditor", "valid": False, "status": {
            "state": "import_failed", "details": {"message": "activity X: bad property"}},
            "actions": [{"title": "Edit Loop", "valid": True, "blocks": [{"title": "Repeat", "actions": [
                {"title": "Schedule Change", "type": "workflow.sub_workflow", "valid": False,
                 "subworkflow_valid": False, "invalid_properties": {"input": "bad"}}]}]}]}

        class Fake:
            @staticmethod
            def get(resource, root=False):
                if resource not in replies:
                    raise pi.SetupError(f"GET {resource} failed (HTTP 404)")
                return replies[resource]

        with tempfile.TemporaryDirectory() as tmp:
            lines = pi.diagnose(Fake(), Path(tmp))
            text = "\n".join(lines)
            self.assertIn(f"variable type {bw.ARRAY_SCHEMA}: found", text)
            self.assertIn("workflow GitOps-ModelEditor: state 'import_failed', valid False, activity X: bad property", text)
            self.assertIn("workflow GitOps-ModelStep: not in the tenant", text)
            self.assertEqual(json.loads((Path(tmp) / "tenant-GitOps-ModelEditor.json").read_text())["name"],
                             "GitOps-ModelEditor")
            self.assertIn("invalid activity 'Schedule Change' (workflow.sub_workflow), stored with no properties: "
                          '{"input": "bad"}', text)
            self.assertEqual(json.loads((Path(tmp) / "tenant-export-sample.json").read_text()), export)
            self.assertIn("workflows", json.loads((Path(tmp) / "tenant-report.json").read_text()))

    def test_saved_ids_are_reused_without_an_api_key(self):
        import prepare_import as pi
        ids, names = pi.discover(self.client(), "GitHub TECOPS-2599", "TECOPS Script Server")
        github = {k: ids[k] for k in pi.GITHUB_IDS}
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "tenant-ids.json"
            pi.save_cache(cache, "443964", "GitHub TECOPS-2599", None, github, names, "2026-12-21T10:00:00Z")
            loaded = pi.load_cache(cache, None, "GitHub TECOPS-2599", None)
            self.assertEqual(loaded[0], github)
            self.assertIsNone(pi.load_cache(cache, "999", "GitHub TECOPS-2599", None))  # other organization
            self.assertIsNone(pi.load_cache(cache, None, "GITHUB", None))  # other target name
            self.assertIsNone(pi.load_cache(cache, None, "GitHub TECOPS-2599", "TECOPS Script Server"))
            pi.save_cache(cache, "443964", "GitHub TECOPS-2599", "TECOPS Script Server", ids, names, "later")
            pi.save_cache(cache, "443964", "GitHub TECOPS-2599", None, github, names, "latest")
            self.assertEqual(pi.load_cache(cache, None, "GitHub TECOPS-2599", "TECOPS Script Server")[0], ids)

            def no_key(_organization):
                raise AssertionError("asked for an API key")

            old = (pi.CACHE, pi._ask_key)
            pi.CACHE, pi._ask_key = cache, no_key
            try:
                out = Path(tmp) / "out"
                args = ["--editor-only", "--github-target", "GitHub TECOPS-2599", "--output", str(out)]
                self.assertEqual(pi.main(args), 0)
                self.assertIn(self.GH_KEY, (out / bw.EDITOR_FILE).read_text())
                self.assertEqual(pi.main(args[:-2] + ["--github-target", "GITHUB", "--output", str(out)]), 1)
                cache.unlink()
                self.assertEqual(pi.main(args), 1)  # no saved IDs and no organization ID
            finally:
                pi.CACHE, pi._ask_key = old

    def test_import_folder_is_ignored_by_git(self):
        import prepare_import as pi
        probe = pi.IMPORT_FOLDER / bw.EDITOR_FILE
        result = subprocess.run(["git", "check-ignore", "-q", str(probe)], cwd=FOLDER, capture_output=True)
        self.assertEqual(result.returncode, 0, f"{probe} is not ignored by Git")


if __name__ == "__main__":
    unittest.main()
