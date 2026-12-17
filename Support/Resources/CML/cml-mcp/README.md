# CML MCP Server with GitHub Copilot CLI

Connect GitHub Copilot CLI to the Model Context Protocol (MCP) server that runs on your pod's Cisco Modeling Labs (CML) controller. You can then work with your CML lab in plain language, for example: "show me my labs", "start all nodes" or "show the BGP EVPN neighbours on Spine-01".

This folder is where you keep your **personal** MCP client file, `mcp.json`. Git ignores every `*.json` file in this folder because the file holds your Base64-encoded credentials. Never commit it.

Official reference: [CML MCP Server Usage](https://developer.cisco.com/docs/modeling-labs/mcp-server-usage/)

---

## Table of Contents

1. [How It Works](#how-it-works)
2. [Prerequisites](#prerequisites)
3. [Step 1 - Check the MCP Server Is Running](#step-1---check-the-mcp-server-is-running)
4. [Step 2 - Get the Client File from Your CML Instance](#step-2---get-the-client-file-from-your-cml-instance)
5. [Step 3 - Encode Your Credentials](#step-3---encode-your-credentials)
6. [Step 4 - Edit the File for Copilot CLI](#step-4---edit-the-file-for-copilot-cli)
7. [Step 5 - Add the Server to Copilot CLI](#step-5---add-the-server-to-copilot-cli)
8. [Step 6 - Test It](#step-6---test-it)
9. [Troubleshooting](#troubleshooting)
10. [Security Notes](#security-notes)
11. [Using Another AI Client](#using-another-ai-client)

---

## How It Works

```
Copilot CLI  --stdio-->  npx mcp-remote  --HTTPS-->  https://<cml>/mcp  (virl2-mcp-server)
                                                         |
                                                         +--> CML REST API (labs, nodes, links)
                                                         +--> PyATS --> lab devices (send_cli_command)
```

- The MCP server runs on the CML controller as the `virl2-mcp-server` service, at the `/mcp` URI.
- Copilot CLI starts `mcp-remote`, a small Node.js bridge that the `npx` command downloads. The bridge forwards MCP calls to the controller over HTTPS.
- The `X-Authorization` header logs you in to CML. The optional `X-PyATS-Authorization` header gives PyATS the device username and password, so the `send_cli_command` tool can run show commands on running nodes.

---

## Prerequisites

| Requirement | Check |
|-------------|-------|
| dCloud AnyConnect VPN connected | See [DCLOUD.md](../../../Labs/DCLOUD.md#dcloud-vpn-connection) |
| Node.js 18 or later (includes `npx`) | `node --version` |
| GitHub Copilot CLI and a GitHub Copilot licence | `copilot --version`. To install it: `npm install -g @github/copilot` |
| A CML user account on your pod | Address and credentials are in [DCLOUD.md](../../../Labs/DCLOUD.md#access-and-credentials) |
| Device credentials (only for `send_cli_command`) | Lab device account in [DCLOUD.md](../../../Labs/DCLOUD.md#large-branch-topology) |

Run the client on **your own laptop**. The dCloud Script Server runs Ubuntu 20.04, and its stock Node.js is probably older than version 18.

---

## Step 1 - Check the MCP Server Is Running

The `virl2-mcp-server` service is **not** started by default. Check it from your laptop, replacing `<cml>` with your pod's CML address:

```bash
curl -sk -o /dev/null -w "%{http_code}\n" https://<cml>/mcp
```

| Result | Meaning |
|--------|---------|
| `502` | The service is stopped. Ask your instructor to start it (see the note below). |
| `401`, `405`, `406` or similar | The service is running. Continue to Step 2. |
| Timeout | The VPN is down, or the address is wrong. |

> **Instructor / CML admin:** log in to Cockpit at `https://<cml>:9090`. Open the **Services** tab, find `virl2-mcp-server`, then **Enable** and **Start** it. In dCloud, this change lasts only for the current session unless you save the session.

---

## Step 2 - Get the Client File from Your CML Instance

1. Open `https://<cml>` in your browser and log in to the CML UI.
2. Go to **Tools > MCP Clients**.
3. The page shows a JSON template that already contains your controller address. Click the copy button, or select all the JSON and copy it.
4. Save it in this folder as **`mcp.json`**:

   ```
   Support/Resources/CML/cml-mcp/mcp.json
   ```

The file you get looks like this:

```json
{
  "mcpServers": {
    "Cisco Modeling Labs CML": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://<cml>/mcp",
        "--header",
        "X-Authorization:${CML_AUTH_HEADER}"
      ],
      "env": {
        "CML_AUTH_HEADER": "Basic <base64_encoded_cml_credentials>"
      }
    }
  }
}
```

Leave `${CML_AUTH_HEADER}` exactly as it is in `args`. When `mcp-remote` starts, it replaces it with the value from the `env` block. You only edit the `env` values.

---

## Step 3 - Encode Your Credentials

Each value is `Basic ` followed by a Base64 string. Always use `echo -n` (or `printf`), so that no newline is added to the encoded value.

**macOS / Linux**

```bash
# CML login -> CML_AUTH_HEADER
echo -n 'cml_username:cml_password' | base64

# Device login -> PYATS_AUTH_HEADER (only for send_cli_command)
echo -n 'device_username:device_password' | base64

# Enable password only -> PYATS_ENABLE_HEADER (optional)
echo -n 'enable_password' | base64
```

**Windows (PowerShell)**

```powershell
[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes('cml_username:cml_password'))
[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes('device_username:device_password'))
[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes('enable_password'))
```

Use single quotes. Some lab passwords contain characters such as `#` or `!`, which the shell treats as special inside double quotes.

---

## Step 4 - Edit the File for Copilot CLI

The CML UI produces a generic template. Make these changes to `mcp.json` for Copilot CLI:

1. **Rename the server key** from `Cisco Modeling Labs CML` to `cml`. Copilot CLI shows the key in tool names, so a short name without spaces is easier to read.
2. **Add `"type": "local"` and `"tools": ["*"]`**. Copilot CLI uses these to start the server as a local process and to allow all of its tools.
3. **Paste your CML credential** into `CML_AUTH_HEADER`. Keep the `Basic ` prefix.
4. **Add the PyATS headers**, so the AI can run show commands on lab devices.
5. **Add `NODE_TLS_REJECT_UNAUTHORIZED=0`**. The pod controller uses a factory self-signed certificate that lists only the name `cml`, not the IP address, so Node.js rejects it otherwise. This setting is for the lab VPN only; see [Security Notes](#security-notes).

The finished file:

```json
{
  "mcpServers": {
    "cml": {
      "type": "local",
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://<cml>/mcp",
        "--header",
        "X-Authorization:${CML_AUTH_HEADER}",
        "--header",
        "X-PyATS-Authorization:${PYATS_AUTH_HEADER}",
        "--header",
        "X-PyATS-Enable:${PYATS_ENABLE_HEADER}"
      ],
      "env": {
        "CML_AUTH_HEADER": "Basic <base64 of cml_username:cml_password>",
        "PYATS_AUTH_HEADER": "Basic <base64 of device_username:device_password>",
        "PYATS_ENABLE_HEADER": "Basic <base64 of enable_password>",
        "NODE_TLS_REJECT_UNAUTHORIZED": "0"
      },
      "tools": ["*"]
    }
  }
}
```

- If the device account logs in directly at privilege 15, or the enable password is the same as the login password, remove the `X-PyATS-Enable` header pair and `PYATS_ENABLE_HEADER`. PyATS then uses the password from `X-PyATS-Authorization`.
- If you do not need `send_cli_command`, remove both PyATS header pairs and their `env` entries.

Check that the file is valid JSON:

```bash
python3 -m json.tool Support/Resources/CML/cml-mcp/mcp.json > /dev/null && echo OK
```

---

## Step 5 - Add the Server to Copilot CLI

Choose **one** of these options.

### Option A - For this session only (recommended for the lab)

Start Copilot CLI from the repository root and point it at your file:

```bash
copilot --additional-mcp-config @Support/Resources/CML/cml-mcp/mcp.json
```

This loads the CML server for this session only and leaves your global Copilot configuration unchanged.

### Option B - Permanently, for every session

Copilot CLI reads its MCP servers from `~/.copilot/mcp-config.json`.

- If that file **does not exist**, copy yours there:

  ```bash
  mkdir -p ~/.copilot && cp Support/Resources/CML/cml-mcp/mcp.json ~/.copilot/mcp-config.json
  ```

- If it **already exists**, do not overwrite it. Open it and add the `"cml": { ... }` block inside the existing `mcpServers` object.

### Option C - Interactively

In a running Copilot CLI session, type `/mcp add` and fill in the form:

| Field | Value |
|-------|-------|
| Server name | `cml` |
| Server type | Local (STDIO) |
| Command | `npx -y mcp-remote https://<cml>/mcp --header X-Authorization:${CML_AUTH_HEADER} --header X-PyATS-Authorization:${PYATS_AUTH_HEADER}` |
| Environment variables | `CML_AUTH_HEADER`, `PYATS_AUTH_HEADER` and `NODE_TLS_REJECT_UNAUTHORIZED=0`, with the values from Step 4 |
| Tools | `*` |

Copilot CLI saves the result in `~/.copilot/mcp-config.json`.

### Confirm the server loaded

In Copilot CLI, run:

```
/mcp show
```

The `cml` server must appear as connected, with its tool list (for example `get_cml_labs`, `get_cml_status` and `send_cli_command`). The first start can take 10 to 30 seconds while `npx` downloads `mcp-remote`.

---

## Step 6 - Test It

Start with read-only prompts:

- "Show me all my CML labs."
- "Give me a summary of my CML server's status and licence."
- "List the nodes in the BGP EVPN Campus lab and their state."

Then try device commands (this needs the PyATS headers):

- "Run `show bgp l2vpn evpn summary` on Spine-01."
- "Show `show nve peers` on Leaf-01 and Leaf-02."

Use a system prompt, or begin your session with:

> You are a network lab assistant specialising in Cisco Modeling Labs (CML). You provide a natural-language interface for lab tasks such as creating labs, adding nodes, linking nodes, configuring nodes and adding annotations. You have tools to interact with the CML server.

> **Careful:** the AI can also stop, wipe or delete nodes and labs. The `BGP EVPN Campus` lab is used by the Catalyst Center modules. Read every tool call that Copilot CLI asks you to approve before you allow it.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---------|--------------|-----|
| `502 Bad Gateway` | `virl2-mcp-server` is not running | See [Step 1](#step-1---check-the-mcp-server-is-running) |
| `401` / authentication failed | Wrong Base64, or a newline was encoded | Encode again with `echo -n` and keep the `Basic ` prefix. To check, run `echo '<b64>' \| base64 -d` |
| `self-signed certificate` / `ERR_TLS_CERT_ALTNAME_INVALID` | Untrusted controller certificate | Add `"NODE_TLS_REJECT_UNAUTHORIZED": "0"` to `env` |
| `npx: command not found` / `spawn npx ENOENT` | Node.js is missing, or not on `PATH` for Copilot CLI | Install Node.js 18 or later. Use the full path, for example `/opt/homebrew/bin/npx` |
| Server is listed but shows no tools | Copilot CLI did not get `"tools": ["*"]` | Add it and restart Copilot CLI |
| `send_cli_command` fails to log in | Device credentials missing or wrong, or the node is not booted | Check `PYATS_AUTH_HEADER` and confirm that the node is green (running) in CML |
| A tool is refused with an ACL error | The CML admin has limited your tools with an MCP ACL | Ask the instructor. This is expected for restricted users. |
| `Unexpected token` when Copilot CLI starts | Invalid JSON | Run `python3 -m json.tool` on the file |

To see detailed `mcp-remote` output, run the bridge by hand. Base64 values are read from your environment:

```bash
CML_AUTH_HEADER="Basic <b64>" NODE_TLS_REJECT_UNAUTHORIZED=0 \
  npx -y mcp-remote https://<cml>/mcp --header 'X-Authorization:${CML_AUTH_HEADER}'
```

---

## Security Notes

- **Base64 is an encoding, not encryption.** Anyone who has `mcp.json` can decode your passwords, so treat the file as a secret. Git ignores `/Support/Resources/CML/cml-mcp/*.json`. Before you commit, run `git status` and check that `mcp.json` is not listed.
- **`NODE_TLS_REJECT_UNAUTHORIZED=0` turns off certificate checks** for the `mcp-remote` process. Use it only on the dCloud lab VPN. Outside the lab, install a CA-signed certificate on the controller, or trust its certificate with `NODE_EXTRA_CA_CERTS` (see the [official doc](https://developer.cisco.com/docs/modeling-labs/mcp-server-usage/)).
- Use the lowest-privilege CML account that does the job. A CML admin can limit tools per user with an MCP ACL file (`CML_MCP_ACL_FILE`); see the official doc.

---

## Using Another AI Client

This project supports Copilot CLI. Other MCP clients use the same `mcp-remote` block. Usually you drop `"type"` and `"tools"` and paste the block into that client's MCP configuration. For Claude Desktop file locations and other client details, see the [official doc](https://developer.cisco.com/docs/modeling-labs/mcp-server-usage/).

---

## Author

**Igor Manassypov**  
Systems Engineer, Cisco Systems  
[imanassy@cisco.com](mailto:imanassy@cisco.com)  
Copyright © 2024–2026 Cisco Systems, Inc. All rights reserved.
