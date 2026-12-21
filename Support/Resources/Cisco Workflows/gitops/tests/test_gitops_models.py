"""Tests for gitops_models.py. Run: python3 -m unittest discover -s Support/Resources/Ansible/gitops/tests"""
import base64
import difflib
import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import gitops_models as gm  # noqa: E402

REGISTRY_PATH = "Projects/BGP_EVPN/gitops.yml"
FOLDER = "Projects/BGP_EVPN/DayNTemplates"
PORTS = f"{FOLDER}/DEFN-CLIENT-PORTS.j2"
LEAF1 = "Leaf-01.dcloud.cisco.com"
LEAF2 = "Leaf-02.dcloud.cisco.com"

READ = gm.tree_reader(str(REPO))


def changed_lines(old, new):
    return [line for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0)
            if line[:1] in "+-" and not line.startswith(("+++", "---"))]


def registry():
    return gm.Registry(READ(REGISTRY_PATH), REGISTRY_PATH)


def ports_model():
    reg = registry()
    return gm.Model(reg, reg.model_config("bgp_evpn.client_ports"), READ)


# A registry with one model of each shape, built on the real DEFN files.
TEST_REGISTRY = f"""
version: 1
fabric:
  id: test
  template_folder: {FOLDER}
pipelines:
  data: {{stages: ['06', '09'], deploy_scope: impacted}}
models:
  - id: test.vrf
    title: VRFs
    file: {FOLDER}/DEFN-VRF.j2
    block: DEFN_VRF
    shape: records
    key: id
    pipeline: data
    fields:
      id: {{type: string, required: true}}
      name: {{type: string, required: true}}
      mdt_default: {{type: string, required: true}}
      mdt_data: {{type: string, required: true}}
  - id: test.vrf_to_node
    title: VRFs per node
    file: {FOLDER}/DEFN-VRF.j2
    block: DEFN_VRF_TO_NODE
    shape: mapping_list
    key: device
    pipeline: data
    fields:
      device: {{type: string, required: true}}
      vrfs: {{type: choice, multiple: true, source: {{file: DEFN-VRF.j2, select: "DEFN_VRF[*].id"}}}}
  - id: test.l2vni
    title: L2 VNI offset
    file: {FOLDER}/DEFN-VNIOFFSETS.j2
    block: L2VNIOFFSET
    shape: scalar
    pipeline: data
    fields:
      value: {{type: int, required: true, min: 1, max: 16000000}}
  - id: test.nac
    title: NAC servers
    file: {FOLDER}/DEFN-NAC.j2
    block: DEFN_NAC_IOT
    shape: records
    key: vrf
    pipeline: data
    fields:
      vrf: {{type: string, required: true}}
      nac_ip: {{type: string, required: true}}
      nac_key: {{type: string, required: true, secret: true}}
"""


def test_model(model_id):
    reg = gm.Registry(TEST_REGISTRY, "test.yml")
    return gm.Model(reg, reg.model_config(model_id), READ)


class ParseTests(unittest.TestCase):
    def test_every_defn_block_is_a_literal(self):
        files = sorted((REPO / "Projects/BGP_EVPN").glob("DayN*/DEFN-*.j2"))
        count = sum(len(gm.parse_blocks(f.read_text(), f.name)) for f in files)
        self.assertEqual(count, 23)

    def test_jinja_booleans_become_python(self):
        blocks = gm.parse_blocks("{% set A = [true, false, none, 'true'] %}")
        self.assertEqual(blocks["A"].value, [True, False, None, "true"])

    def test_comments_are_ignored(self):
        blocks = gm.parse_blocks("{# {% set A = 1 %} #}\n{% set B = 2 %}")
        self.assertEqual(list(blocks), ["B"])

    def test_expressions_are_rejected(self):
        with self.assertRaises(gm.ModelError):
            gm.parse_blocks("{% set A = B ~ 'x' %}")
        with self.assertRaises(gm.ModelError):
            gm.parse_blocks("{% set A = 1 %}{% set A = 2 %}")

    def test_every_string_edit_changes_one_line(self):
        for path in sorted((REPO / "Projects/BGP_EVPN").glob("DayN*/DEFN-*.j2")):
            text = path.read_text()
            doc = gm.Document(text, path.name)
            for name in doc.blocks:
                for keys in _string_paths(doc.value(name)):
                    edited = gm.Document(text, path.name)
                    edited.replace(name, keys, "EDITED")
                    self.assertEqual(edited.get(name, keys), "EDITED")
                    self.assertEqual(len(changed_lines(text, edited.text)), 2, f"{path.name} {name} {keys}")

    def test_unsafe_text_is_refused(self):
        doc = gm.Document("{% set A = ['x'] %}")
        for bad in ["a'b", 'a"b', "a\\b", "a{b", "a}b", "a\nb", "café"]:
            with self.assertRaises(gm.ModelError):
                doc.replace("A", (0,), bad)


def _string_paths(value, path=()):
    if isinstance(value, str):
        yield path
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _string_paths(item, path + (key,))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _string_paths(item, path + (index,))


class DocumentEditTests(unittest.TestCase):
    def test_append_copies_the_layout_of_the_previous_record(self):
        text = READ(PORTS)
        doc = gm.Document(text)
        rec = {"port": "GigabitEthernet1/0/8", "vlan": "101", "description": "new", "portfast": False, "mode": "access"}
        doc.append("DEFN_CLIENT_PORTS", (LEAF1,), rec)
        added = [line for line in changed_lines(text, doc.text) if line.startswith("+")]
        self.assertIn("+    {'port': 'GigabitEthernet1/0/8', 'vlan': '101', 'description': 'new', "
                      "'portfast': false, 'mode': 'access'}", added)
        self.assertEqual(doc.get("DEFN_CLIENT_PORTS", (LEAF1, 5)), rec)

    def test_append_keeps_compact_style(self):
        text = READ(f"{FOLDER}/DEFN-VRF.j2")
        doc = gm.Document(text)
        doc.append("DEFN_VRF", (), {"id": "904", "name": "gold", "mdt_default": "239.190.0.4", "mdt_data": "239.190.4.0"})
        self.assertIn("{'id':'904','name':'gold', 'mdt_default':'239.190.0.4', 'mdt_data':'239.190.4.0'}", doc.text)

    def test_remove_first_middle_last_and_only(self):
        doc = gm.Document("{% set A = [\n  'a',\n  'b',\n  'c'\n] %}")
        doc.remove("A", (1,))
        self.assertEqual(doc.value("A"), ["a", "c"])
        doc.remove("A", (1,))
        self.assertEqual(doc.value("A"), ["a"])
        self.assertTrue(doc.text.endswith("'a'\n] %}"))
        doc.remove("A", (0,))
        self.assertEqual(doc.value("A"), [])
        doc.append("A", (), "z")
        self.assertEqual(doc.value("A"), ["z"])

    def test_set_list_keeps_the_aligned_style(self):
        text = READ(f"{FOLDER}/DEFN-ROLES.j2")
        doc = gm.Document(text)
        doc.set_list("DEFN_NODE_ROLES", ("SPINE",), ["Spine-01.dcloud.cisco.com", "Spine-03.dcloud.cisco.com"])
        self.assertEqual(changed_lines(text, doc.text),
                         ["-               'Spine-02.dcloud.cisco.com'],",
                          "+               'Spine-03.dcloud.cisco.com'],"])


class ClientPortsModelTests(unittest.TestCase):
    def test_current_model_is_valid(self):
        self.assertEqual(ports_model().validate(), [])

    def test_records_labels_and_options(self):
        model = ports_model()
        labels = [r.label for r in model.records()]
        self.assertEqual(len(labels), 10)
        # The description is example data that editor runs change, so only the format is checked.
        self.assertRegex(labels[0], r"^Leaf-01 · GigabitEthernet1/0/3 · vlan \d+ · [^·]+ · access · portfast$")
        self.assertEqual(model.options("vlan"), ["101", "102", "201", "221"])
        self.assertEqual(model.parents(), [LEAF1, LEAF2])

    def test_update_changes_one_line_and_records_a_summary(self):
        model = ports_model()
        model.update([[LEAF1, "GigabitEthernet1/0/3"]], {"vlan": "102", "portfast": False})
        self.assertEqual(len(changed_lines(model.original, model.doc.text)), 2)
        self.assertEqual(model.changes, ["update Leaf-01 GigabitEthernet1/0/3: vlan 101, portfast true -> vlan 102, portfast false"])

    def test_add_and_remove_keep_the_device_list(self):
        model = ports_model()
        devices = model.doc.value("DEFN_CLIENT_PORT_DEVICES")
        model.add(LEAF2, {"port": "GigabitEthernet1/0/10-12", "vlan": "101,201", "description": "uplinks",
                          "portfast": False, "mode": "trunk"})
        model.remove([[LEAF2, "GigabitEthernet1/0/7"]])
        self.assertEqual(model.doc.value("DEFN_CLIENT_PORT_DEVICES"), devices)
        self.assertEqual(model.validate(), [])
        self.assertEqual(len(changed_lines(model.original, model.doc.text)), 2)

    def test_rejected_changes_leave_the_model_unchanged(self):
        cases = [
            ("update", {"vlan": "101,102"}, "exactly one VLAN"),
            ("update", {"vlan": "999"}, "not allowed"),
            ("update", {"description": "it's"}, "printable ASCII"),
            ("update", {"description": "x{"}, "printable ASCII"),
            ("update", {"port": "Gi 1/0/3"}, "interface name"),
            ("update", {"port": "GigabitEthernet1/0/4"}, "used twice"),
            ("update", {"mode": "routed"}, "must be one of"),
            ("add", {"port": "GigabitEthernet1/0/2-4", "vlan": "101", "description": "x", "portfast": True, "mode": "access"}, "overlaps"),
            ("add", {"port": "GigabitEthernet1/0/9", "vlan": "", "description": "x", "portfast": True, "mode": "trunk"}, "at least one VLAN"),
            ("add", {"port": "GigabitEthernet1/0/9", "vlan": "101", "portfast": True, "mode": "access"}, "description is required"),
        ]
        for action, values, message in cases:
            model = ports_model()
            with self.assertRaises(gm.ModelError, msg=str(values)) as ctx:
                if action == "update":
                    model.update([[LEAF1, "GigabitEthernet1/0/3"]], values)
                else:
                    model.add(LEAF1, values)
            self.assertIn(message, str(ctx.exception))
            self.assertEqual(model.doc.text, model.original)
            self.assertEqual(model.changes, [])

    def test_impacted_devices(self):
        model = ports_model()
        self.assertEqual(model.impacted_devices(), [])
        model.update([[LEAF1, "GigabitEthernet1/0/3"]], {"vlan": "102"})
        model.remove([[LEAF2, "GigabitEthernet1/0/7"]])
        self.assertEqual(model.impacted_devices(), [LEAF1, LEAF2])
        self.assertIsNone(test_model("test.vrf").impacted_devices())

    def test_coerce(self):
        model = ports_model()
        self.assertEqual(model.coerce("vlan", ["101", "201"], ""), "101,201")
        self.assertIsNone(model.coerce("vlan", [], ""))
        self.assertIs(model.coerce("portfast", ["false"], ""), False)
        self.assertEqual(model.coerce("description", [], "  text  "), "text")
        with self.assertRaises(gm.ModelError):
            model.coerce("mode", ["access", "trunk"], "")


class OtherShapeTests(unittest.TestCase):
    def test_records_shape(self):
        model = test_model("test.vrf")
        self.assertEqual([r.key for r in model.records()], ["901", "902", "903"])
        model.update([[None, "902"]], {"name": "blue2"})
        self.assertEqual(len(changed_lines(model.original, model.doc.text)), 2)

    def test_mapping_list_shape(self):
        model = test_model("test.vrf_to_node")
        self.assertEqual(model.options("vrfs"), ["901", "902", "903"])
        model.update([[None, "Border-01.dcloud.cisco.com"]], {"vrfs": ["902"]})
        self.assertEqual(model.doc.value("DEFN_VRF_TO_NODE")["Border-01.dcloud.cisco.com"], ["902"])
        with self.assertRaises(gm.ModelError):
            model.update([[None, "Leaf-01.dcloud.cisco.com"]], {"vrfs": ["999"]})

    def test_scalar_shape(self):
        model = test_model("test.l2vni")
        model.update([[None, "value"]], {"value": 60000})
        self.assertIn("{% set L2VNIOFFSET = 60000 %}", model.doc.text)
        with self.assertRaises(gm.ModelError):
            model.update([[None, "value"]], {"value": 0})

    def test_secret_fields_are_masked(self):
        model = test_model("test.nac")
        self.assertIn(gm.MASK, model.records()[0].label)
        self.assertIn(gm.MASK, model.table())
        reg = gm.Registry(TEST_REGISTRY, "test.yml")
        secret = next(iter(reg.secret_values(READ)))
        model.update([[None, "blue"]], {"nac_key": "NewKey1"})
        diff = model.diff(reg.secret_values(READ) | {"NewKey1"})
        self.assertNotIn(secret, diff)
        self.assertNotIn("NewKey1", diff)


class RegistryTests(unittest.TestCase):
    def test_real_registry(self):
        reg = registry()
        self.assertEqual(reg.unit_for_path(PORTS), ("bgp_evpn.client_ports", "dayn-data"))
        self.assertIsNone(reg.unit_for_path(f"{FOLDER}/FABRIC-VRF.j2"))
        self.assertIsNone(reg.unit_for_path(f"{FOLDER}/FUNC-CLIENT-PORTS.j2"))
        self.assertIsNone(reg.unit_for_path(f"{FOLDER}/BGP-EVPN-BUILD.yml"))
        self.assertEqual(reg.unit_for_path(f"{FOLDER}/DEFN-VRF.j2"), ("bgp_evpn.defn", "dayn-data"))
        self.assertIsNone(reg.unit_for_path("README.md"))
        self.assertEqual(len(reg.secret_values(READ)), 1)
        self.assertEqual(gm.registry_path_for(PORTS), REGISTRY_PATH)

    def test_schema_errors(self):
        base = READ(REGISTRY_PATH)
        bad = {
            "unknown pipeline": base.replace("    pipeline: dayn-data\n    # Kept", "    pipeline: nope\n    # Kept"),
            "bad id": base.replace("id: bgp_evpn.client_ports", "id: Client Ports"),
            "unknown validator": base.replace("validators: [interface]", "validators: [nope]"),
            "label name": base.replace("{description}", "{nope}"),
            "folder traversal": base.replace("template_folder: Projects/BGP_EVPN/DayNTemplates",
                                             "template_folder: Projects/../etc"),
            "stage": base.replace("stages: ['06', '09']\n    deploy_scope: impacted", "stages: ['01']"),
            "model on FABRIC logic": base.replace("file: Projects/BGP_EVPN/DayNTemplates/DEFN-CLIENT-PORTS.j2",
                                                  "file: Projects/BGP_EVPN/DayNTemplates/FABRIC-CLIENT-PORTS.j2"),
            "deploy rule on FUNC logic": base.replace("pattern: Projects/BGP_EVPN/DayNTemplates/DEFN-*.j2",
                                                      "pattern: Projects/BGP_EVPN/DayNTemplates/FUNC-*.j2"),
            "deploy rule on everything": base.replace("pattern: Projects/BGP_EVPN/DayNTemplates/DEFN-*.j2",
                                                      "pattern: Projects/BGP_EVPN/DayNTemplates/*"),
            "source on FABRIC logic": base.replace("file: DEFN-OVERLAY.j2", "file: FABRIC-OVERLAY.j2"),
            "old files key": base + "files: []\n",
            "devices_from_parent on records": base.replace("shape: device_records", "shape: records"),
            "not yaml": "fabric: [",
        }
        for name, text in bad.items():
            with self.assertRaises(gm.ModelError, msg=name):
                gm.Registry(text, "x.yml")


class GitopsBlockTests(unittest.TestCase):
    def test_round_trip(self):
        block = gm.render_gitops_block(["bgp_evpn.client_ports"], "2027-02-12T22:00:00Z", "Europe/London", "op@example.com")
        body = "Change ports.\n\n" + block + "\n"
        self.assertEqual(gm.parse_gitops_block(body), {
            "models": ["bgp_evpn.client_ports"], "implement_at": "2027-02-12T22:00:00Z",
            "timezone": "Europe/London", "requested_by": "op@example.com", "devices": None})
        self.assertIsNone(gm.parse_gitops_block("no block"))
        with_devices = gm.render_gitops_block(["bgp_evpn.client_ports"], "on-merge", "UTC", "op", [LEAF1])
        self.assertEqual(gm.parse_gitops_block(with_devices)["devices"], [LEAF1])
        unquoted = "<!-- gitops\nmodels: [bgp_evpn.client_ports]\nimplement_at: 2027-02-12T22:00:00Z\n-->"
        self.assertEqual(gm.parse_gitops_block(unquoted)["implement_at"], "2027-02-12T22:00:00Z")

    def test_invalid_blocks(self):
        for body in ["<!-- gitops\nmodels: [x]\nimplement_at: on-merge\n-->",
                     "<!-- gitops\nmodels: [bgp_evpn.x]\nimplement_at: tomorrow\n-->",
                     "<!-- gitops\n[: \n-->"]:
            with self.assertRaises(gm.ModelError):
                gm.parse_gitops_block(body)


class EditorFlowTests(unittest.TestCase):
    def start(self):
        reg_text = READ(REGISTRY_PATH)
        paths = gm.editor_needed_files(reg_text, REGISTRY_PATH, PORTS)
        self.assertEqual(paths[0], PORTS)
        files = {p: READ(p) for p in paths}
        return gm.editor_start(reg_text, REGISTRY_PATH, PORTS, files, "a" * 40)

    def test_update_flow_with_json_answers(self):
        state = self.start()
        view = gm.editor_view(state)
        self.assertEqual(view["actions"], list(gm.ACTIONS))
        label = view["records"][0]
        state, nxt = gm.editor_choose(state, json.dumps([label]), "update selected", json.dumps(["vlan", "description"]), "")
        self.assertEqual(nxt, "ask")
        ask = gm.editor_ask(state)
        self.assertEqual((ask["field"], ask["options"]), ("vlan", ["101", "102", "201", "221", "add 102", "add 201", "add 221", "remove 101"]))
        state, nxt = gm.editor_answer(state, json.dumps(["102"]), "")
        self.assertEqual((nxt, gm.editor_ask(state)["field"]), ("ask", "description"))
        state, nxt = gm.editor_answer(state, "[]", "moved-port")
        self.assertEqual(nxt, "loop")
        self.assertIn("Pending changes", gm.editor_view(state)["body"])
        state, nxt = gm.editor_choose(state, "", "review and submit", "", "")
        self.assertEqual(nxt, "review")
        review = gm.editor_review(state, "op@example.com")
        self.assertTrue(review["changed"])
        self.assertEqual(review["file"], PORTS)
        self.assertIn("-    {'port': 'GigabitEthernet1/0/3', 'vlan': '101'", review["diff"])
        self.assertIn("Requested-by: op@example.com", review["commit_message"])
        self.assertTrue(review["pr_title"].startswith("gitops(client_ports): update Leaf-01"))

    def test_bad_answer_is_reported_and_not_applied(self):
        state = self.start()
        label = gm.editor_view(state)["records"][0]
        state, _ = gm.editor_choose(state, [label], "update selected", ["vlan"], "")
        state, nxt = gm.editor_answer(state, ["101", "102"], "")
        self.assertEqual(nxt, "loop")
        self.assertIn("exactly one VLAN", gm.editor_view(state)["body"])
        self.assertFalse(gm.editor_review(state)["changed"])

    def test_add_flow_asks_every_field(self):
        state = self.start()
        state, nxt = gm.editor_choose(state, [], "add new", [], LEAF2)
        answers = {"port": ([], "GigabitEthernet1/0/9"), "vlan": (["221"], ""), "description": ([], "printer"),
                   "portfast": (["true"], ""), "mode": (["access"], "")}
        asked = []
        while nxt == "ask":
            field = gm.editor_ask(state)["field"]
            asked.append(field)
            state, nxt = gm.editor_answer(state, *answers[field])
        self.assertEqual(asked, ["port", "vlan", "description", "portfast", "mode"])
        self.assertEqual(gm.editor_review(state)["summary"],
                         ["add Leaf-02 GigabitEthernet1/0/9: vlan 221, description printer, portfast true, mode access"])

    def test_remove_cancel_and_missing_choices(self):
        state = self.start()
        labels = gm.editor_view(state)["records"]
        state, nxt = gm.editor_choose(state, labels[:2], "remove selected", [], "")
        self.assertEqual(nxt, "loop")
        self.assertEqual(len(gm.editor_view(state)["records"]), 8)
        _, nxt = gm.editor_choose(state, [], "update selected", [], "")
        self.assertEqual(nxt, "loop")
        _, nxt = gm.editor_choose(state, [], "cancel", [], "")
        self.assertEqual(nxt, "cancel")
        bad, nxt = gm.editor_choose(state, ["not a record"], "remove selected", [], "")
        self.assertIn("no longer in the model", bad["error"])


class WorkflowStepTests(unittest.TestCase):
    """The editor as the Cisco Workflows Python activity runs it: text in, text out."""

    @staticmethod
    def github_b64(text):
        raw = base64.b64encode(text.encode()).decode()
        return "\n".join(raw[i:i + 60] for i in range(0, len(raw), 60)) + "\n"

    def step(self, *argv):
        out = gm.workflow_step(list(argv))
        self.assertEqual(set(out), set(gm.WORKFLOW_OUTPUTS))
        return out

    def test_whole_session(self):
        out = self.step("inputs", "imanassypov/TECOPS-2599", "main", PORTS)
        self.assertEqual((out["error"], out["value"]), ("", REGISTRY_PATH))
        reg_b64 = self.github_b64(READ(REGISTRY_PATH))
        paths = json.loads(self.step("needed", reg_b64, REGISTRY_PATH, PORTS)["paths"])
        files = ""
        for path in paths:
            files = self.step("collect", files, path, self.github_b64(READ(path)))["value"]
        out = self.step("start", REGISTRY_PATH, reg_b64, PORTS, files, "b" * 40)
        self.assertEqual((out["error"], out["next_step"], out["editing"]), ("", "choose", "true"))
        state = out["state"]
        view = self.step("view", state)
        self.assertEqual(json.loads(view["records"])[0], "-")
        label = json.loads(view["records"])[1]
        out = self.step("choose", state, repr(["-", label]), "update selected", json.dumps(["vlan"]), "-")
        self.assertEqual((out["next_step"], out["editing"]), ("ask", "true"))
        ask = self.step("ask", out["state"])
        self.assertEqual(json.loads(ask["options"]), ["-"] + ["101", "102", "201", "221", "add 102", "add 201", "add 221", "remove 101"])
        self.assertEqual(ask["input_kind"], "choose")
        out = self.step("answer", out["state"], json.dumps(["102"]), "")
        mode = self.step("choose", out["state"], json.dumps([json.loads(self.step("view", out["state"])["records"])[1]]),
                         "update selected", json.dumps(["mode"]), "-")
        self.assertEqual(self.step("ask", mode["state"])["input_kind"], "choose_one")
        self.assertEqual(out["next_step"], "loop")
        # A typed field: "-" keeps the current value.
        label = json.loads(self.step("view", out["state"])["records"])[1]  # the label now shows vlan 102
        typed = self.step("choose", out["state"], json.dumps([label]), "update selected", json.dumps(["description"]), "-")
        ask = self.step("ask", typed["state"])
        self.assertEqual(ask["input_kind"], "type")
        self.assertIn("Type `-` to keep the current value", ask["body"])
        kept = self.step("answer", typed["state"], "", " - ")
        self.assertEqual(kept["error"], "no new values were given")  # shown as "Not applied", nothing changes
        self.assertEqual(json.loads(kept["state"])["text"], json.loads(out["state"])["text"])
        out = self.step("choose", out["state"], "[]", "review and submit", "[]", "-")
        self.assertEqual((out["next_step"], out["editing"]), ("review", "false"))
        review = self.step("review", out["state"], "op@example.com", "2027-02-12T22:00:00Z", "Europe/London",
                           "Fri 12 Feb 2027 22:00 Europe/London")
        self.assertEqual((review["changed"], review["value"]), ("true", PORTS))
        self.assertTrue(review["branch_name"].startswith("gitops/client-ports/"))
        body = json.loads('"' + review["pr_body_json"] + '"')
        block = gm.parse_gitops_block(body)
        self.assertEqual((block["implement_at"], block["devices"]), ("2027-02-12T22:00:00Z", [LEAF1]))
        self.assertIn("+    {'port': 'GigabitEthernet1/0/3', 'vlan': '102'", body)
        content = base64.b64decode(review["content_b64"]).decode()
        self.assertIn("'vlan': '102'", content)
        json.loads('{"message": "' + review["commit_message_json"] + '"}')
        self.assertEqual(self.step("decide", '["create pull request"]')["next_step"], "create")
        self.assertEqual(self.step("decide", "cancel")["next_step"], "cancel")
        self.assertEqual(self.step("decide", "")["next_step"], "cancel")

    def test_base64_with_literal_line_breaks(self):
        # Cisco Workflows passed GitHub's content with its line breaks as backslash + n.
        text = READ(REGISTRY_PATH)
        literal = self.github_b64(text).replace("\n", "\\n")
        self.assertIn("\\n", literal)
        out = gm.workflow_step(["needed", literal, REGISTRY_PATH, PORTS, "200"])
        self.assertEqual(out["error"], "")
        self.assertEqual(json.loads(out["paths"])[0], PORTS)

    def test_vlan_list_add_and_remove(self):
        model = ports_model()
        recs = model.records()
        a, b = recs[0], recs[1]  # Leaf-01 Gi1/0/3 (vlan 101) and Gi1/0/4 (vlan 102)
        state = gm.editor_start(READ(REGISTRY_PATH), REGISTRY_PATH, PORTS,
                                {p: READ(p) for p in gm.editor_needed_files(READ(REGISTRY_PATH), REGISTRY_PATH, PORTS)},
                                "c" * 40)
        state, _ = gm.editor_choose(state, [a.label, b.label], "update selected", ["mode", "vlan"], None)
        state, _ = gm.editor_answer(state, ["trunk"], "")
        ask = gm.editor_ask(state)
        self.assertIn("add 201", ask["options"])
        self.assertIn("remove 101", ask["options"])  # on one of the two ports
        state, nxt = gm.editor_answer(state, ["add 201", "remove 102"], "")
        self.assertEqual((nxt, state["error"]), ("loop", ""))
        _, model = gm._model_from_state(state)
        got = {r.key: r.values["vlan"] for r in model.records() if r.parent == a.parent and r.key in (a.key, b.key)}
        self.assertEqual(got, {a.key: "101,201", b.key: "201"})  # each port's own list changed
        # Mixing a new list with add/remove entries is refused, and so is an empty trunk.
        for answer, message in ((["101", "add 201"], "not both"), (["remove 101", "remove 201"], "at least one VLAN")):
            st, _ = gm.editor_choose(state, [model.records()[0].label], "update selected", ["vlan"], None)
            st, _ = gm.editor_answer(st, answer, "")
            self.assertIn(message, st["error"])

    def test_long_titles_end_at_a_word(self):
        title = gm._shorten("gitops(client_ports): update Leaf-01 GigabitEthernet1/0/3: description client-red-01", 72)
        self.assertEqual(title, "gitops(client_ports): update Leaf-01 GigabitEthernet1/0/3...")
        self.assertLessEqual(len(title), 72)
        self.assertEqual(gm._shorten("short", 72), "short")

    def test_missing_files_are_explained(self):
        out = gm.workflow_step(["needed", "", REGISTRY_PATH, PORTS, "404"])
        self.assertEqual(out["next_step"], "error")
        self.assertIn(f"{REGISTRY_PATH} was not found (GitHub answered 404). Check the Repository and Branch", out["error"])
        out = gm.workflow_step(["collect", "", PORTS, "", "403"])
        self.assertIn("GitHub refused to read", out["error"])
        ok = gm.workflow_step(["collect", "", PORTS, self.github_b64("x"), "200"])
        self.assertEqual(ok["error"], "")

    def test_bad_inputs_are_reported(self):
        for argv in [("inputs", "not a repo", "main", PORTS), ("inputs", "a/b", "main;rm", PORTS),
                     ("inputs", "a/b", "main", f"{FOLDER}/FABRIC-NVE.j2"), ("inputs", "a/b", "main", "Projects/../x/DEFN-A.j2"),
                     ("view", "not json"), ("nope",)]:
            out = gm.workflow_step(list(argv))
            self.assertEqual(out["next_step"], "error", argv)
            self.assertTrue(out["error"], argv)


if __name__ == "__main__":
    unittest.main()
