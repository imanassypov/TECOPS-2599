"""Tests for gitops_dispatch.py."""
import datetime
import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import gitops_dispatch as gd  # noqa: E402
import gitops_models as gm  # noqa: E402

REGISTRY_PATH = "Projects/BGP_EVPN/gitops.yml"
PORTS = "Projects/BGP_EVPN/DayNTemplates/DEFN-CLIENT-PORTS.j2"
VRF = "Projects/BGP_EVPN/DayNTemplates/DEFN-VRF.j2"
FABRIC = "Projects/BGP_EVPN/DayNTemplates/FABRIC-CLIENT-PORTS.j2"
NOW = datetime.datetime(2027, 2, 12, 22, 0, tzinfo=datetime.timezone.utc)
RUNNER = "~/TECOPS-2599/Support/Resources/Ansible/gitops/gitops-run.sh"
LEAF1 = "Leaf-01.dcloud.cisco.com"


def pr(number, merged="2027-02-12T21:50:00Z", labels=(), body=""):
    return {"number": number, "merged_at": merged, "labels": [{"name": n} for n in labels], "body": body}


def block(at="on-merge", devices=None):
    return "Change.\n\n" + gm.render_gitops_block(["bgp_evpn.client_ports"], at, "UTC", "op", devices)


def registries():
    return {REGISTRY_PATH: gm.Registry((REPO / REGISTRY_PATH).read_text(), REGISTRY_PATH)}


def decide(prs, files, status=None, now=NOW):
    return gd.decide("imanassypov/TECOPS-2599", prs, files, registries(), status, RUNNER, now)


def labels_added(actions):
    out = []
    for a in map(json.loads, actions):
        if a["method"] == "POST" and a["path"].endswith("/labels"):
            out.append((int(a["path"].split("/")[-2]), json.loads(a["body"])["labels"][0]))
    return out


def labels_removed(actions):
    return [(int(a["path"].split("/")[-3]), a["path"].split("/")[-1])
            for a in map(json.loads, actions) if a["method"] == "DELETE"]


class ScanTests(unittest.TestCase):
    def test_scan_picks_new_and_active_merges(self):
        prs = [pr(1), pr(2, labels=["gitops-deployed"]), pr(3, labels=["gitops-pending"]),
               pr(4, merged="2026-12-01T00:00:00Z"), {"number": 5, "merged_at": None},
               pr(6, labels=["gitops-deploying"])]
        self.assertEqual(gd.scan(prs, NOW), [1, 3, 6])
        self.assertEqual(gd.running_job(prs), "pr-6")


class DecideTests(unittest.TestCase):
    def test_on_merge_change_without_block_deploys_to_every_target(self):
        actions, start, prs = decide([pr(12)], {12: [PORTS]})
        self.assertEqual(labels_added(actions), [(12, "gitops-pending")])
        self.assertEqual(start, f"{RUNNER} start pr-12 --file DEFN-CLIENT-PORTS.j2 --all-hosts")
        self.assertEqual(prs, [12])

    def test_editor_change_deploys_to_its_devices(self):
        _, start, _ = decide([pr(12, body=block(devices=[LEAF1]))], {12: [PORTS]})
        self.assertEqual(start, f"{RUNNER} start pr-12 --file DEFN-CLIENT-PORTS.j2 --host {LEAF1}")
        _, start, _ = decide([pr(12, body=block(devices=[]))], {12: [PORTS]})
        self.assertTrue(start.endswith("--skip-deploy"))

    def test_scheduled_change_waits_then_starts(self):
        body = block("2027-02-12T23:00:00Z", [LEAF1])
        actions, start, _ = decide([pr(12, body=body)], {12: [PORTS]})
        self.assertEqual((labels_added(actions), start), ([(12, "gitops-pending")], ""))
        later = NOW + datetime.timedelta(hours=1)
        actions, start, _ = decide([pr(12, labels=["gitops-pending"], body=body)], {12: [PORTS]}, now=later)
        self.assertEqual(actions, [])
        self.assertIn("start pr-12", start)

    def test_change_to_the_same_file_joins_the_scheduled_one(self):
        prs = [pr(12, labels=["gitops-pending"], body=block("2027-02-12T23:00:00Z", [LEAF1])),
               pr(13, body=block(devices=["Leaf-02.dcloud.cisco.com"]))]
        actions, start, _ = decide(prs, {12: [PORTS], 13: [PORTS]})
        self.assertEqual((labels_added(actions), start), ([(13, "gitops-pending")], ""))
        prs[1]["labels"] = [{"name": "gitops-pending"}]
        _, start, numbers = decide(prs, {12: [PORTS], 13: [PORTS]}, now=NOW + datetime.timedelta(hours=1))
        self.assertEqual(numbers, [12, 13])
        self.assertIn("--host Leaf-01.dcloud.cisco.com --host Leaf-02.dcloud.cisco.com", start)

    def test_other_files_do_not_wait(self):
        prs = [pr(12, labels=["gitops-pending"], body=block("2027-02-12T23:00:00Z")), pr(13)]
        _, start, numbers = decide(prs, {12: [PORTS], 13: [VRF]})
        self.assertEqual(numbers, [13])
        self.assertIn("--file DEFN-VRF.j2 --all-hosts", start)

    def test_late_merge_and_missed_time(self):
        late = pr(12, merged="2027-02-12T21:50:00Z", body=block("2027-02-12T20:00:00Z"))
        actions, start, _ = decide([late], {12: [PORTS]})
        self.assertEqual((labels_added(actions), start), ([(12, "gitops-reschedule")], ""))
        missed = pr(12, merged="2027-02-12T10:00:00Z", labels=["gitops-pending"], body=block("2027-02-12T12:00:00Z"))
        actions, start, _ = decide([missed], {12: [PORTS]})
        self.assertEqual(labels_removed(actions), [(12, "gitops-pending")])
        self.assertEqual(labels_added(actions), [(12, "gitops-reschedule")])

    def test_logic_only_change_is_not_deployed(self):
        actions, start, _ = decide([pr(12)], {12: [FABRIC]})
        self.assertEqual((labels_added(actions), start), ([(12, "gitops-none")], ""))

    def test_pipeline_settings_choose_the_devices(self):
        text = (REPO / REGISTRY_PATH).read_text()
        body = block(devices=[LEAF1])
        for old, new, expected in (("deploy_scope: impacted", "deploy_scope: all", "--all-hosts"),
                                   ("stages: ['06', '09']", "stages: ['06']", "--skip-deploy")):
            regs = {REGISTRY_PATH: gm.Registry(text.replace(old, new), REGISTRY_PATH)}
            _, start, _ = gd.decide("imanassypov/TECOPS-2599", [pr(12, body=body)], {12: [PORTS]}, regs, None, RUNNER, NOW)
            self.assertTrue(start.endswith(expected), start)
        regs = {REGISTRY_PATH: gm.Registry(text.replace("stages: ['06', '09']", "stages: []"), REGISTRY_PATH)}
        actions, start, _ = gd.decide("imanassypov/TECOPS-2599", [pr(12)], {12: [PORTS]}, regs, None, RUNNER, NOW)
        self.assertEqual((labels_added(actions), start), ([(12, "gitops-none")], ""))

    def test_bad_block_is_not_deployed(self):
        bad = pr(12, body="<!-- gitops\nmodels: [bgp_evpn.client_ports]\nimplement_at: soon\n-->")
        actions, start, _ = decide([bad], {12: [PORTS]})
        self.assertEqual((labels_added(actions), start), ([(12, "gitops-reschedule")], ""))

    def test_running_job_blocks_new_starts_and_is_reported_when_done(self):
        prs = [pr(11, labels=["gitops-deploying"]), pr(12)]
        _, start, _ = decide(prs, {11: [PORTS], 12: [VRF]}, {"action": "status", "state": "running"})
        self.assertEqual(start, "")
        actions, start, _ = decide(prs, {11: [PORTS], 12: [VRF]}, {"action": "status", "state": "succeeded", "job": "pr-11"})
        self.assertIn((11, "gitops-deployed"), labels_added(actions))
        self.assertIn((11, "gitops-deploying"), labels_removed(actions))
        self.assertIn("start pr-12", start)
        actions, _, _ = decide(prs, {11: [PORTS]}, {"action": "status", "state": "failed", "log_tail": "boom"})
        self.assertIn((11, "gitops-failed"), labels_added(actions))
        self.assertTrue(any("boom" in json.loads(json.loads(a)["body"]).get("body", "")
                            for a in actions if json.loads(a)["path"].endswith("/comments")))

    def test_unsafe_names_never_reach_the_command_line(self):
        evil = "Projects/BGP_EVPN/DayNTemplates/DEFN-x;rm -rf ~.j2"
        actions, start, _ = decide([pr(12)], {12: [evil]})
        self.assertEqual((labels_added(actions), start), ([(12, "gitops-none")], ""))
        with self.assertRaises(gd.DispatchError):
            gd.decide("a/b", [], {}, registries(), None, "x; rm -rf /", NOW)
        with self.assertRaises(gd.DispatchError):
            gd.decide("not a repo", [], {}, registries(), None, RUNNER, NOW)

    def test_started_reply(self):
        self.assertEqual(labels_added(gd.started("a/b", {"action": "started", "job": "pr-12"}, [12])), [(12, "gitops-deploying")])
        self.assertEqual(gd.started("a/b", {"action": "busy"}, [12]), [])
        self.assertEqual(labels_added(gd.started("a/b", {"action": "error", "message": "x"}, [12])), [(12, "gitops-failed")])


def graphql_list(*prs):
    return json.dumps({"data": {"repository": {"pullRequests": {"nodes": [
        {"number": p["number"], "mergedAt": p["merged_at"], "labels": {"nodes": p["labels"]}} for p in prs]}}}})


def graphql_pr(number, body, *paths):
    return json.dumps({"data": {"repository": {"pullRequest": {
        "number": number, "body": body, "files": {"nodes": [{"path": p} for p in paths]}}}}})


class DispatchStepTests(unittest.TestCase):
    def test_text_in_text_out(self):
        import base64
        inputs = gd.dispatch_step(["inputs", "imanassypov/TECOPS-2599", RUNNER])
        self.assertEqual((inputs["next_step"], inputs["owner"], inputs["name"]), ("ok", "imanassypov", "TECOPS-2599"))
        self.assertEqual(json.loads(inputs["body"])["variables"], {"owner": "imanassypov", "name": "TECOPS-2599"})
        self.assertEqual(gd.dispatch_step(["inputs", "imanassypov/TECOPS-2599", "x; id"])["next_step"], "error")
        now = gd._stamp(datetime.datetime.now(datetime.timezone.utc))
        scan = gd.dispatch_step(["scan", graphql_list(pr(12, merged=now), pr(11, merged=now, labels=["gitops-none"]))])
        self.assertEqual(json.loads(scan["numbers"]), ["12"])
        prs = scan["value"]
        details = gd.dispatch_step(["collect_pr", "", "12", graphql_pr(12, block(devices=[LEAF1]), PORTS)])["value"]
        self.assertEqual(json.loads(gd.dispatch_step(["registries", details])["paths"]), [REGISTRY_PATH])
        content = base64.encodebytes((REPO / REGISTRY_PATH).read_bytes()).decode()
        regs = gd.dispatch_step(["collect_registry", "", REGISTRY_PATH, "200", json.dumps({"content": content})])["value"]
        missing = gd.dispatch_step(["collect_registry", regs, "Projects/X/gitops.yml", "404", '{"message": "Not Found"}'])
        self.assertEqual(json.loads(missing["value"]).keys(), {REGISTRY_PATH})
        job = gd.dispatch_step(["job", prs, RUNNER])
        self.assertEqual((job["job"], job["command"], job["next_step"]), ("", "", "decide"))
        out = gd.dispatch_step(["decide", "imanassypov/TECOPS-2599", prs, details, regs, "", RUNNER])
        self.assertEqual((out["error"], out["next_step"]), ("", "start"))
        self.assertTrue(out["start_command"].endswith(f"start pr-12 --file DEFN-CLIENT-PORTS.j2 --host {LEAF1}"))
        first = json.loads(out["actions"])[0]
        action = gd.dispatch_step(["action", first])
        self.assertEqual((action["method"], action["path"]), ("POST", "/repos/imanassypov/TECOPS-2599/issues/12/labels"))
        bad = json.dumps({"method": "PUT", "path": "/user", "body": ""})
        self.assertEqual(gd.dispatch_step(["action", bad])["next_step"], "error")
        self.assertEqual(gd.dispatch_step(["decide", "bad", prs, details, regs, "", RUNNER])["next_step"], "error")

    def test_graphql_errors_stop_the_run(self):
        for reply in ('{"errors": [{"message": "Bad credentials"}]}', '{"data": {"repository": null}}', "<html>"):
            out = gd.dispatch_step(["scan", reply])
            self.assertEqual(out["next_step"], "error", reply)
        self.assertIn("Bad credentials", gd.dispatch_step(["scan", '{"errors": [{"message": "Bad credentials"}]}'])["error"])

    def test_ssh_replies(self):
        deploying = json.dumps([pr(11, labels=["gitops-deploying"])])
        job = gd.dispatch_step(["job", deploying, RUNNER])
        self.assertEqual((job["command"], job["next_step"]), (f"{RUNNER} status pr-11", "status"))
        noisy = 'Last login: today\n$ gitops-run.sh status pr-11\n{"action": "status", "job": "pr-11", "state": "succeeded"}\n$ '
        self.assertEqual(gd._reply(noisy)["state"], "succeeded")
        self.assertIsNone(gd._reply("bash: gitops-run.sh: No such file or directory"))
        out = gd.dispatch_step(["started", "a/b", noisy.replace('"status"', '"started"', 1), "[11]"])
        self.assertIn("gitops-deploying", out["actions"])
        out = gd.dispatch_step(["started", "a/b", "Permission denied", "[11]"])
        self.assertIn("no reply from the Script Server", out["actions"])


if __name__ == "__main__":
    unittest.main()
