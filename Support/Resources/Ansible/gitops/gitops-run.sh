#!/usr/bin/env bash
# Thin GitOps runner on the Script Server. The Cisco Workflows "GitOps Dispatcher"
# calls it over SSH when merged DEFN data-model changes are due. Scheduling and the
# choice of files and devices happen in Cisco Workflows; this script only runs the
# Ansible stages.
#
#   gitops-run.sh start <job> --file DEFN-X.j2 [--file ...] (--host H [--host ...] | --all-hosts | --skip-deploy)
#   gitops-run.sh status <job>
#
# start   Fast-forwards this repository copy to origin/main, then runs, in the
#         background, stage 06 for the listed files and stage 09 for the listed
#         hosts (or every target, or none). Returns at once. One job at a time.
#         Starting a job that is still running reports it again; starting a job
#         that has finished runs it again (a retry).
# status  Reports running, succeeded or failed, with the end of the log.
#
# Every call prints one line of JSON and exits 0 when it handled the request,
# including refusals such as "busy". A job ID looks like pr-12 or pr-12-15.
# State and logs: ~/.gitops-run (GITOPS_STATE overrides it).
# Usage and design: Support/Resources/Ansible/gitops/README.md
set -euo pipefail
umask 077

here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo="${GITOPS_REPO:-$(cd -- "$here/../../../.." && pwd)}"
ansible_dir="$repo/Support/Resources/Ansible"
state="${GITOPS_STATE:-$HOME/.gitops-run}"
playbook="${GITOPS_ANSIBLE_PLAYBOOK:-${GITOPS_VENV:-$HOME/tecops-venv}/bin/ansible-playbook}"

job_re='^pr(-[0-9]{1,7}){1,8}$'
file_re='^DEFN-[A-Za-z0-9._-]{1,100}\.j2$'
host_re='^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$'

# reply KEY VALUE [KEY VALUE ...]: print one JSON object and stop.
reply() {
  python3 -c 'import json, sys; a = sys.argv[1:]; print(json.dumps(dict(zip(a[0::2], a[1::2]))))' "$@"
  exit 0
}

now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# set_status JOB KEY VALUE ...: update the job's status file (written whole, then renamed).
set_status() {
  local job="$1"; shift
  python3 - "$state/$job.json" "$job" "$@" <<'PY'
import json, os, sys
path, job, args = sys.argv[1], sys.argv[2], sys.argv[3:]
try:
    data = json.load(open(path))
except (OSError, ValueError):
    data = {}
data.update(dict(zip(args[0::2], args[1::2])), job=job)
with open(path + ".tmp", "w") as out:
    json.dump(data, out)
os.replace(path + ".tmp", path)
PY
}

job_state() {  # job_state JOB: the state field, or nothing
  python3 -c 'import json, sys; print(json.load(open(sys.argv[1])).get("state", ""))' "$state/$1.json" 2>/dev/null || true
}

# The lock is a folder: mkdir creates it or fails, in one step. lock/pid holds the
# process ID of the running job and lock/job its job ID.
lock_alive() {
  local pid
  pid="$(cat "$state/lock/pid" 2>/dev/null || true)"
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null
}

take_lock() {
  mkdir "$state/lock" 2>/dev/null && return 0
  lock_alive && return 1
  rm -rf "$state/lock"
  mkdir "$state/lock" 2>/dev/null
}

# ---- background part -------------------------------------------------------
rc06="not run"
rc09=skipped

end_job() {
  local result=failed
  if [[ "$rc06" == 0 && ( "$rc09" == 0 || "$rc09" == skipped ) ]]; then result=succeeded; fi
  set_status "$job" state "$result" rc06 "$rc06" rc09 "$rc09" finished "$(now)"
  echo "=== $(now) job $job $result"
  rm -rf "$state/lock"
}

run_job() {  # run_job JOB MODE: the vars files are already written by start
  job="$1"
  local mode="$2"
  echo "$$" > "$state/lock/pid"
  trap end_job EXIT
  cd "$ansible_dir"
  echo "=== $(now) stage 06 for job $job"
  rc06=0
  "$playbook" playbooks/06_sync_templates.yml -e "@$state/$job.06.json" || rc06=$?
  echo "=== stage 06 exit code $rc06"
  if [[ "$rc06" == 0 && "$mode" != skip ]]; then
    echo "=== $(now) stage 09 for job $job"
    rc09=0
    "$playbook" playbooks/09_deploy_composite_template.yml -e "@$state/$job.09.json" || rc09=$?
    echo "=== stage 09 exit code $rc09"
  fi
}

# ---- commands ----------------------------------------------------------------
start() {
  local job="${1:-}"
  shift || true
  [[ "$job" =~ $job_re ]] || reply action error message "job must look like pr-12 or pr-12-15"
  local files=() hosts=() mode=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --file)
        [[ "${2:-}" =~ $file_re ]] || reply action error message "--file must be a DEFN-*.j2 file name"
        files+=("$2"); shift 2 ;;
      --host)
        [[ "${2:-}" =~ $host_re ]] || reply action error message "--host must be a hostname"
        [[ -z "$mode" || "$mode" == hosts ]] || reply action error message "use only one of --host, --all-hosts, --skip-deploy"
        mode=hosts; hosts+=("$2"); shift 2 ;;
      --all-hosts|--skip-deploy)
        [[ -z "$mode" ]] || reply action error message "use only one of --host, --all-hosts, --skip-deploy"
        [[ "$1" == --all-hosts ]] && mode=all || mode=skip
        shift ;;
      *) reply action error message "unknown argument" ;;
    esac
  done
  [[ ${#files[@]} -gt 0 ]] || reply action error message "give at least one --file"
  [[ -n "$mode" ]] || reply action error message "give --host, --all-hosts or --skip-deploy"
  [[ -x "$playbook" ]] || reply action error message "ansible-playbook not found at $playbook"
  mkdir -p "$state"

  if ! take_lock; then
    if [[ "$(cat "$state/lock/job" 2>/dev/null || true)" == "$job" ]]; then
      reply action started message "job $job is already running" job "$job" log "$state/$job.log"
    fi
    reply action busy message "another job is running; try again later" job "$job"
  fi
  echo "$$" > "$state/lock/pid"
  echo "$job" > "$state/lock/job"
  fail() { rm -rf "$state/lock"; reply action error message "$1" job "$job"; }

  # Deploy only what is on main: this copy must be a clean main, fast-forwarded.
  [[ "$(git -C "$repo" rev-parse --abbrev-ref HEAD 2>/dev/null)" == main ]] || fail "the Script Server copy is not on main"
  [[ -z "$(git -C "$repo" status --porcelain --untracked-files=no)" ]] || fail "the Script Server copy has local changes"
  git -C "$repo" fetch --quiet origin main 2>/dev/null || fail "git fetch origin main failed"
  git -C "$repo" merge --ff-only --quiet origin/main 2>/dev/null || fail "could not fast-forward to origin/main"

  # A finished job of the same ID is a retry: keep its files under a time stamp.
  if [[ -f "$state/$job.json" ]]; then
    local old
    old="$(date -u +%Y%m%dT%H%M%SZ)"
    for ext in json log 06.json 09.json; do
      [[ -f "$state/$job.$ext" ]] && mv "$state/$job.$ext" "$state/$job.$old.$ext"
    done
  fi
  python3 - "$state/$job" "$job" "$mode" "${#files[@]}" "${files[@]}" ${hosts[@]+"${hosts[@]}"} <<'PY'
import json, sys
base, job, mode, count = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
files, hosts = sys.argv[5:5 + count], sys.argv[5 + count:]
json.dump({"template_gitops_only_files": files, "gitops_runner_job": job}, open(base + ".06.json", "w"))
json.dump({"composite_deploy_limit_hostnames": hosts} if mode == "hosts" else {}, open(base + ".09.json", "w"))
PY
  set_status "$job" state running started "$(now)" head "$(git -C "$repo" rev-parse HEAD)" \
    files "${files[*]}" hosts "$([[ $mode == hosts ]] && echo "${hosts[*]}" || echo "$mode")"

  # setsid detaches the job from the SSH session so it outlives the call. A
  # background job of a script is not a process group leader, so setsid does not
  # fork and $! is the job's own process ID.
  local detach=()
  command -v setsid >/dev/null && detach=(setsid)
  ${detach[@]+"${detach[@]}"} nohup bash "$here/gitops-run.sh" _run "$job" "$mode" > "$state/$job.log" 2>&1 < /dev/null &
  echo "$!" > "$state/lock/pid"
  reply action started message "job $job started" job "$job" log "$state/$job.log"
}

status() {
  local job="${1:-}" lost=no
  [[ "$job" =~ $job_re ]] || reply action error message "job must look like pr-12 or pr-12-15"
  [[ -f "$state/$job.json" ]] || reply action error message "job $job not found" job "$job"
  if [[ "$(job_state "$job")" == running ]] && ! { [[ "$(cat "$state/lock/job" 2>/dev/null || true)" == "$job" ]] && lock_alive; }; then
    lost=yes
  fi
  python3 - "$state/$job.json" "$state/$job.log" "$lost" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
try:
    tail = "".join(open(sys.argv[2], errors="replace").readlines()[-30:])
except OSError:
    tail = ""
if sys.argv[3] == "yes":
    data["state"] = "failed"
    tail += "\n(the job stopped without writing a result)"
data.update(action="status", log_tail=tail)
print(json.dumps(data))
PY
}

case "${1:-}" in
  start) shift; start "$@" ;;
  status) shift; status "$@" ;;
  _run) shift; run_job "$@" ;;
  *) reply action error message "usage: gitops-run.sh start <job> --file F ... (--host H ... | --all-hosts | --skip-deploy) | status <job>" ;;
esac
