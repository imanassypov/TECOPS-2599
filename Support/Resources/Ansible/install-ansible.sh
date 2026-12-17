#!/bin/bash
# =============================================================================
#  TECOPS-2599 — Ansible Environment Setup
#  Installs all prerequisites for playbooks 1.0 – 10.0
#
#  Tested on: Ubuntu 22.04 / 24.04
#  Run as a regular user with sudo privileges
#
#  All Python packages are installed inside an isolated virtual environment
#  at ~/tecops-venv to avoid conflicts with system Python packages.
# =============================================================================
set -e

VENV_DIR="$HOME/tecops-venv"

echo "============================================================"
echo "  TECOPS-2599 — Ansible Environment Setup"
echo "============================================================"

# ── 0. Preflight: keep the system python3 at the distro default ───────────────
# Ubuntu's own tools (apt, add-apt-repository, update-motd, unattended-upgrades,
# hwe-support-status, landscape-sysinfo) run /usr/bin/python3 and import
# compiled modules such as apt_pkg and netifaces. Those are built only for the
# distro's default Python: 3.8 on 20.04, 3.10 on 22.04, 3.12 on 24.04.
#
# Rule: this script NEVER repoints /usr/bin/python3 and never registers a
# python or python3 alternative. Lab tooling uses python3.10 explicitly and
# runs from the venv created in step 3.
#
# Some base images arrive with /usr/bin/python3 repointed (for example to
# python3.9 via update-alternatives), which breaks the tools above with
# "No module named 'apt_pkg'". The block below repairs only that case; on a
# correct system it changes nothing. The same check runs again in step 8.

# Prints the distro default interpreter, e.g. /usr/bin/python3.8
system_python_default() {
    local ver
    ver=$(sed -n 's/^default-version *= *//p' /usr/share/python3/debian_defaults 2>/dev/null)
    if [ -n "$ver" ] && [ -x "/usr/bin/$ver" ]; then
        readlink -f "/usr/bin/$ver"
    fi
}

pkg_installed() {
    dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -q 'ok installed'
}

# Succeeds when /usr/bin/python3 resolves to the distro default and can import
# the distro's compiled modules (only those whose packages are installed).
system_python_ok() {
    local mods=()
    [ "$(readlink -f /usr/bin/python3)" = "$SYSTEM_PY" ] || return 1
    pkg_installed python3-apt && mods+=(apt_pkg)
    pkg_installed python3-netifaces && mods+=(netifaces)
    if [ ${#mods[@]} -gt 0 ]; then
        /usr/bin/python3 -c "import $(IFS=,; echo "${mods[*]}")" 2>/dev/null || return 1
    fi
}

echo ""
echo "[ 0/9 ] Preflight: checking that system python3 is the distro default..."
# Remove stale 'alias python=python3.x' lines that would shadow the venv python
sed -i "/alias python=/d" ~/.bashrc ~/.bash_aliases 2>/dev/null || true
unalias python 2>/dev/null || true

SYSTEM_PY=$(system_python_default)
if [ -z "$SYSTEM_PY" ]; then
    echo "  Cannot determine the distro default python3 — leaving /usr/bin/python3 unchanged"
elif system_python_ok; then
    echo "  /usr/bin/python3 → $SYSTEM_PY (distro default) — no change needed"
else
    CURRENT_PY=$(readlink -f /usr/bin/python3)
    if [ "$CURRENT_PY" != "$SYSTEM_PY" ]; then
        echo "  /usr/bin/python3 → ${CURRENT_PY:-missing}; restoring distro default $SYSTEM_PY..."
        sudo update-alternatives --install /usr/bin/python3 python3 "$SYSTEM_PY" 2
        sudo update-alternatives --set python3 "$SYSTEM_PY"
    fi
    if ! system_python_ok; then
        echo "  ERROR: system python3 ($SYSTEM_PY) cannot import the distro's compiled modules."
        echo "         Check: /usr/bin/python3 -c 'import apt_pkg, netifaces'"
        exit 1
    fi
    echo "  /usr/bin/python3 → $SYSTEM_PY (distro default restored)"
fi

# ── 1. System update ──────────────────────────────────────────────────────────
echo ""
echo "[ 1/9 ] Updating apt package lists..."
# || true prevents set -e from aborting on pre-existing GPG/repo warnings
# (e.g. expired Grafana/Jenkins keys common on shared lab jumpboxes)
sudo apt-get update || true

# ── 2. Python 3.10 ────────────────────────────────────────────────────────────
echo ""
echo "[ 2/9 ] Installing Python 3.10..."
# Ubuntu 20.04 focal is EOL — the deadsnakes PPA no longer provides packages
# for focal. Build Python 3.10 from source instead.
# Python 3.10 satisfies ansible 9.x (ansible-core 2.16) which needs Python >=3.10.
if command -v python3.10 &>/dev/null; then
    echo "  python3.10 already installed: $(python3.10 --version)"
else
    echo "  Building Python 3.10 from source..."
    PYTHON310_VERSION="3.10.16"
    sudo apt-get install -y --no-install-recommends \
        build-essential libssl-dev zlib1g-dev libncurses5-dev \
        libncursesw5-dev libreadline-dev libsqlite3-dev libgdbm-dev \
        libdb5.3-dev libbz2-dev libexpat1-dev liblzma-dev libffi-dev \
        tk-dev curl
    TMP_SRC=$(mktemp -d)
    curl -fsSL "https://www.python.org/ftp/python/${PYTHON310_VERSION}/Python-${PYTHON310_VERSION}.tgz" \
        -o "${TMP_SRC}/Python-${PYTHON310_VERSION}.tgz"
    tar -xf "${TMP_SRC}/Python-${PYTHON310_VERSION}.tgz" -C "${TMP_SRC}"
    pushd "${TMP_SRC}/Python-${PYTHON310_VERSION}" > /dev/null
    ./configure --prefix=/usr/local --enable-optimizations --with-ensurepip=install 2>&1 | tail -3
    make -j"$(nproc)" 2>&1 | tail -3
    sudo make altinstall 2>&1 | tail -3
    popd > /dev/null
    rm -rf "${TMP_SRC}"
fi

# Verify the python3.10 binary is available. Do NOT register it as python or
# python3 through update-alternatives (see step 0): call python3.10 explicitly,
# or use the venv, whose bin/ provides python and python3 once activated.
python3.10 --version

# ── 3. Virtual environment ────────────────────────────────────────────────────
echo ""
echo "[ 3/9 ] Creating virtual environment at $VENV_DIR..."
# If an existing venv was built with a different Python (e.g. 3.9 from a
# previous failed run), remove it so python3.10 creates a clean one.
if [ -d "$VENV_DIR" ]; then
    EXISTING_PY=$("$VENV_DIR/bin/python3" --version 2>&1 | awk '{print $2}')
    if [[ "$EXISTING_PY" != 3.10* ]]; then
        echo "  Existing venv uses Python $EXISTING_PY — removing and recreating with Python 3.10..."
        rm -rf "$VENV_DIR"
    else
        echo "  Existing venv already uses Python $EXISTING_PY — reusing."
    fi
fi
# Use python3.10 explicitly — system python3 may still point to 3.8 on focal
python3.10 -m venv "$VENV_DIR"

# Activate the venv for the remainder of this script
# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

echo "  Virtual environment active: $(which python3) ($(python3 --version))"

# Make pip refuse to install outside a venv, so lab dependencies can never land
# in the system Python (/usr/lib/python3/dist-packages, /usr/local/lib/python3.x)
export PIP_REQUIRE_VIRTUALENV=1

# Upgrade pip inside the venv
python3 -m pip install --upgrade pip

# Persist venv activation for all future shell sessions
ACTIVATE_LINE="source \"$VENV_DIR/bin/activate\""
if ! grep -qF "$ACTIVATE_LINE" ~/.bashrc; then
    echo "" >> ~/.bashrc
    echo "# TECOPS-2599 — activate Ansible virtual environment" >> ~/.bashrc
    echo "$ACTIVATE_LINE" >> ~/.bashrc
    echo "  Added venv activation to ~/.bashrc"
else
    echo "  ~/.bashrc already contains venv activation — skipping"
fi

# ── 4. Ansible ────────────────────────────────────────────────────────────────
echo ""
echo "[ 4/9 ] Installing Ansible into venv..."
# ansible 9.x ships ansible-core 2.16 — required to support the latest
# cisco.catalystcenter collection (>=2.4.0 requires ansible-core >=2.16).
# ansible 9.x requires Python >=3.10 (venv uses Python 3.10 — satisfied).
pip install 'ansible>=9.0.0,<10.0.0'
ansible --version

# ── 5. Python SDK dependencies ────────────────────────────────────────────────
echo ""
echo "[ 5/9 ] Installing Python SDK dependencies into venv..."

# libssh-dev — C library required to build ansible-pylibssh (see below)
# Must be installed before pip attempts to compile the extension module.
sudo apt-get install -y --no-install-recommends libssh-dev

# catalystcentersdk — required by cisco.catalystcenter collection
#   Used by: playbooks 1.0 (Site Hierarchy) and 2.0 (Settings)
pip install 'catalystcentersdk>=2.3.7.9,<3.0.0'

# dnacentersdk — required by cisco.dnac collection
#   Used by: playbooks 3.0 (Credentials) through 9.0 (Provision Composite)
pip install 'dnacentersdk>=2.11.0'

# github-clone — used by playbook 6.0 (Templates GitHub integration)
pip install github-clone

# paramiko — SSH transport library; fallback backend for ansible.netcommon network_cli
#   Used by: backup-lab-configs.yml (playbook 10.0)
pip install 'paramiko>=2.11'

# ansible-pylibssh — preferred SSH backend for ansible.netcommon network_cli
#   Used by: backup-lab-configs.yml (playbook 10.0)
#   Without this, network_cli falls back to paramiko which fails with
#   "transport shut down or saw EOF" on Python 3.10+ when connecting to
#   Cisco IOS-XE/NX-OS devices via interactive PTY shells.
#   Requires libssh-dev (installed above via apt) for the C extension build.
pip install 'ansible-pylibssh>=1.4.0'

# ── 6. Ansible Galaxy collections ─────────────────────────────────────────────
echo ""
echo "[ 6/9 ] Installing Ansible Galaxy collections..."
# Collections are installed to ~/.ansible/collections (user scope) so they
# persist independently of the venv and are available to all playbooks.

# cisco.catalystcenter — new collection namespace
#   Used by: playbooks 1.0 (Site Hierarchy), 2.0 (Settings)
ansible-galaxy collection install 'cisco.catalystcenter:==2.1.3' --force

# cisco.dnac — legacy collection namespace
#   Used by: playbooks 3.0 (Credentials) through 9.0 (Provision Composite)
ansible-galaxy collection install 'cisco.dnac:==6.46.0' --force

# ansible.utils — utility filters/plugins required by both cisco collections
#   Used by: playbooks 1.0, 2.0, 3.0
ansible-galaxy collection install 'ansible.utils:==5.1.2' --force

# community.general — general-purpose modules (git_config, uri extras, etc.)
#   Used by: playbook 6.0 (Templates GitHub integration)
ansible-galaxy collection install 'community.general:==10.7.0' --force

# cisco.ios — SSH-based IOS device management
#   Used by: playbook 10.0 (Backup My Configs)
ansible-galaxy collection install 'cisco.ios:>=4.0.0' --force

# cisco.nxos — SSH-based NX-OS device management
#   Used by: playbook 10.0 (Backup My Configs)
ansible-galaxy collection install 'cisco.nxos:>=5.0.0' --force

# ── 7. Vault password file ────────────────────────────────────────────────────
echo ""
echo "[ 7/9 ] Checking vault password file..."
if [ ! -f "$HOME/.vault_pass" ]; then
    echo "  WARNING: ~/.vault_pass not found."
    echo "  Create it before running any playbook:"
    echo "    echo 'YourVaultPassword' > ~/.vault_pass && chmod 600 ~/.vault_pass"
else
    chmod 600 "$HOME/.vault_pass"
    echo "  ~/.vault_pass exists — permissions set to 600."
fi

# ── 8. Verify ─────────────────────────────────────────────────────────────────
echo ""
echo "[ 8/9 ] Verifying installation..."

echo ""
echo "--- Virtual environment ---"
echo "  Path:   $VIRTUAL_ENV"
echo "  Python: $(python3 --version)"

echo ""
echo "--- Ansible version ---"
ansible --version

echo ""
echo "--- Installed Python packages ---"
pip show catalystcentersdk dnacentersdk ansible paramiko ansible-pylibssh | grep -E '^(Name|Version)'

echo ""
echo "--- Installed Ansible collections ---"
ansible-galaxy collection list | grep -E 'cisco\.|ansible\.utils|community\.general'

echo ""
echo "--- System python3 (must stay at the distro default) ---"
echo "  /usr/bin/python3 → $(readlink -f /usr/bin/python3)"
if [ -z "$SYSTEM_PY" ]; then
    echo "  Skipped: distro default python3 unknown"
elif ! system_python_ok; then
    echo "  ERROR: /usr/bin/python3 is not $SYSTEM_PY or cannot import apt_pkg/netifaces."
    echo "         Ubuntu tools (apt, motd, unattended-upgrades) will fail. Re-run this script"
    echo "         or restore it with: update-alternatives --set python3 $SYSTEM_PY"
    exit 1
else
    echo "  OK"
fi

echo ""
echo "============================================================"
echo "  Setup complete!"
echo ""
echo "  The virtual environment is at: $VENV_DIR"
echo "  It will activate automatically in new shell sessions via ~/.bashrc."
echo "  To activate it now in your current shell, run:"
echo "    source \"$VENV_DIR/bin/activate\""
echo ""
echo "  Next steps:"
echo "  1. Activate the venv in your current shell (see above)"
echo "  2. Create the vault password file (if not done already):"
echo "     echo 'YourVaultPassword' > ~/.vault_pass && chmod 600 ~/.vault_pass"
echo "  3. Update vault.yml in the root of each playbook directory"
echo "     with your Catalyst Center credentials, then encrypt it:"
echo "     ansible-vault encrypt vault.yml --vault-password-file ~/.vault_pass"
echo "============================================================"
