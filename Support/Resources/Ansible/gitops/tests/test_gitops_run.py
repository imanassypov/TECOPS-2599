"""Tests for gitops-run.sh with a stub ansible-playbook and throwaway git repositories.

Run from Support/Resources/Ansible/gitops:  python3 -m unittest discover -s tests
"""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "gitops-run.sh"

# Records each call and the vars file it got; STUB_RC_06 / STUB_RC_09 set the exit codes.
STUB = """#!/usr/bin/env bash
stage="$(basename "$1" | cut -c1-2)"
vars="${3#@}"
printf '%s %s\\n' "$stage" "$(cat "$vars")" >> "$STUB_CALLS"
sleep "${STUB_SLEEP:-0}"
code="STUB_RC_$stage"
exit "${!code:-0}"
"""


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


class GitopsRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        origin, self.clone = self.tmp / "origin.git", self.tmp / "clone"
        git(self.tmp, "init", "--bare", "-b", "main", str(origin))
        git(self.tmp, "clone", str(origin), str(self.clone))
        git(self.clone, "config", "user.email", "t@example.com")
        git(self.clone, "config", "user.name", "t")
        (self.clone / "Support/Resources/Ansible").mkdir(parents=True)
        (self.clone / "Support/Resources/Ansible/ansible.cfg").write_text("[defaults]\n")
        git(self.clone, "add", ".")
        git(self.clone, "commit", "-m", "init")
        git(self.clone, "push", "-u", "origin", "main")
        stub = self.tmp / "ansible-playbook"
        stub.write_text(STUB)
        stub.chmod(0o755)
        self.state, self.calls = self.tmp / "state", self.tmp / "calls"
        self.env = dict(os.environ, GITOPS_REPO=str(self.clone), GITOPS_STATE=str(self.state),
                        GITOPS_ANSIBLE_PLAYBOOK=str(stub), STUB_CALLS=str(self.calls))

    def tearDown(self):
        for _ in range(50):  # let a background job finish before removing its files
            if not (self.state / "lock").exists():
                break
            time.sleep(0.1)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_script(self, *args, **env):
        result = subprocess.run(["bash", str(SCRIPT), *args], env=dict(self.env, **env),
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1, result.stdout)
        return json.loads(lines[0])

    def wait(self, job):
        for _ in range(100):
            reply = self.run_script("status", job)
            if reply["state"] != "running":
                return reply
            time.sleep(0.1)
        self.fail(f"{job} is still running")

    def stub_calls(self):
        if not self.calls.exists():
            return []
        return [(line[:2], json.loads(line[3:])) for line in self.calls.read_text().splitlines()]

    def test_hosts_run_both_stages_for_those_hosts(self):
        reply = self.run_script("start", "pr-12", "--file", "DEFN-CLIENT-PORTS.j2",
                                "--host", "Leaf-01.dcloud.cisco.com", "--host", "Leaf-02.dcloud.cisco.com")
        self.assertEqual((reply["action"], reply["job"]), ("started", "pr-12"))
        status = self.wait("pr-12")
        self.assertEqual((status["state"], status["rc06"], status["rc09"]), ("succeeded", "0", "0"))
        self.assertEqual(self.stub_calls(), [
            ("06", {"template_gitops_only_files": ["DEFN-CLIENT-PORTS.j2"], "gitops_runner_job": "pr-12"}),
            ("09", {"composite_deploy_limit_hostnames": ["Leaf-01.dcloud.cisco.com", "Leaf-02.dcloud.cisco.com"]}),
        ])
        self.assertFalse((self.state / "lock").exists())

    def test_all_hosts_and_skip_deploy(self):
        self.run_script("start", "pr-1", "--file", "DEFN-VRF.j2", "--file", "DEFN-OVERLAY.j2", "--all-hosts")
        self.assertEqual(self.wait("pr-1")["state"], "succeeded")
        self.run_script("start", "pr-2", "--file", "DEFN-VRF.j2", "--skip-deploy")
        self.assertEqual(self.wait("pr-2")["rc09"], "skipped")
        calls = self.stub_calls()
        self.assertEqual([c[0] for c in calls], ["06", "09", "06"])
        self.assertEqual(calls[0][1]["template_gitops_only_files"], ["DEFN-VRF.j2", "DEFN-OVERLAY.j2"])
        self.assertEqual(calls[1][1], {})

    def test_stage_06_failure_stops_the_job(self):
        self.run_script("start", "pr-3", "--file", "DEFN-VRF.j2", "--all-hosts", STUB_RC_06="2")
        status = self.wait("pr-3")
        self.assertEqual((status["state"], status["rc06"], status["rc09"]), ("failed", "2", "skipped"))
        self.assertIn("stage 06 exit code 2", status["log_tail"])
        self.assertEqual([c[0] for c in self.stub_calls()], ["06"])

    def test_one_job_at_a_time(self):
        self.assertEqual(self.run_script("start", "pr-4", "--file", "DEFN-VRF.j2", "--all-hosts",
                                         STUB_SLEEP="1")["action"], "started")
        self.assertEqual(self.run_script("start", "pr-5", "--file", "DEFN-VRF.j2", "--all-hosts")["action"], "busy")
        again = self.run_script("start", "pr-4", "--file", "DEFN-VRF.j2", "--all-hosts")
        self.assertEqual((again["action"], again["message"]), ("started", "job pr-4 is already running"))
        self.assertEqual(self.wait("pr-4")["state"], "succeeded")
        self.assertEqual(self.run_script("start", "pr-5", "--file", "DEFN-VRF.j2", "--all-hosts")["action"], "started")
        self.wait("pr-5")

    def test_bad_input_is_refused_before_anything_runs(self):
        for args in (["start", "12", "--file", "DEFN-VRF.j2", "--all-hosts"],
                     ["start", "pr-1", "--file", "DEFN-x;rm -rf ~.j2", "--all-hosts"],
                     ["start", "pr-1", "--file", "FABRIC-VRF.j2", "--all-hosts"],
                     ["start", "pr-1", "--file", "DEFN-VRF.j2", "--host", "a b"],
                     ["start", "pr-1", "--file", "DEFN-VRF.j2", "--host", "a", "--all-hosts"],
                     ["start", "pr-1", "--file", "DEFN-VRF.j2"],
                     ["start", "pr-1", "--all-hosts"],
                     ["start", "pr-1", "--file", "DEFN-VRF.j2", "--all-hosts", "--extra"],
                     ["status", "pr-1;id"],
                     ["deploy"]):
            self.assertEqual(self.run_script(*args)["action"], "error", args)
        self.assertEqual(self.stub_calls(), [])
        self.assertFalse((self.state / "lock").exists())

    def test_repository_copy_must_be_clean_main(self):
        (self.clone / "Support/Resources/Ansible/ansible.cfg").write_text("changed\n")
        reply = self.run_script("start", "pr-6", "--file", "DEFN-VRF.j2", "--all-hosts")
        self.assertEqual((reply["action"], reply["message"]), ("error", "the Script Server copy has local changes"))
        git(self.clone, "checkout", "--", ".")
        git(self.clone, "checkout", "-b", "other")
        self.assertEqual(self.run_script("start", "pr-6", "--file", "DEFN-VRF.j2", "--all-hosts")["message"],
                         "the Script Server copy is not on main")
        git(self.clone, "checkout", "main")
        self.assertFalse((self.state / "lock").exists())
        self.assertEqual(self.stub_calls(), [])

    def test_fast_forwards_to_origin_main(self):
        other = self.tmp / "other"
        git(self.tmp, "clone", str(self.tmp / "origin.git"), str(other))
        (other / "new.txt").write_text("x\n")
        git(other, "add", ".")
        git(other, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-m", "merge")
        git(other, "push")
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=other, capture_output=True, text=True).stdout.strip()
        self.run_script("start", "pr-7", "--file", "DEFN-VRF.j2", "--skip-deploy")
        self.assertEqual(self.wait("pr-7")["head"], head)
        self.assertTrue((self.clone / "new.txt").exists())

    def test_finished_job_runs_again_and_keeps_the_old_files(self):
        self.run_script("start", "pr-8", "--file", "DEFN-VRF.j2", "--skip-deploy", STUB_RC_06="1")
        self.assertEqual(self.wait("pr-8")["state"], "failed")
        self.run_script("start", "pr-8", "--file", "DEFN-VRF.j2", "--skip-deploy")
        self.assertEqual(self.wait("pr-8")["state"], "succeeded")
        self.assertEqual(len(list(self.state.glob("pr-8.*Z.json"))), 1)

    def test_job_without_a_live_process_is_failed(self):
        self.state.mkdir()
        (self.state / "pr-9.json").write_text(json.dumps({"job": "pr-9", "state": "running"}))
        status = self.run_script("status", "pr-9")
        self.assertEqual(status["state"], "failed")
        self.assertIn("stopped without writing a result", status["log_tail"])
        self.assertEqual(self.run_script("status", "pr-10")["action"], "error")


if __name__ == "__main__":
    unittest.main()
