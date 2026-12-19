# One research host for two people

Run the stack once on a trusted machine with Docker Engine 28+ in Linux container mode and Docker Compose v2. Use a host that both people can reach by SSH over a private network or existing VPN. Keep this machine running. Each person signs in with their own Folio account. New research belongs to its creator; history created before accounts were added remains shared between signed-in users. Provider keys and quotas stay on the host and are shared.

Anyone with access to the host's loopback interface can create an account and use the dashboard. Use a dedicated, trusted host and keep ports 8000 and 8501 closed to the network.

## Start on the host

1. From the repository root, create a private `.env` only if missing. On Windows, use a folder accessible only to the operator and run the following in PowerShell.

   ```powershell
   if (-not (Test-Path .env)) { Copy-Item .env.example .env }
   ```

   On Linux, use `(umask 077 && cp -n .env.example .env)` and `chmod 600 .env`.

2. In a private editor, set `GEMINI_API_KEY` and `TAVILY_API_KEY` on the host. Exported shell values take precedence over [Compose's local env file](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/). Set `MODEL_NAME` to a Gemini model enabled for your account if the repository default is unavailable. Blank keys support startup and offline checks only.

   Only the API receives the two keys at runtime. The build context excludes local env files and storage. Keep Docker access and the host folder private. Docker administrators can inspect container environments. Avoid printing or sharing `docker compose config` output, environment dumps or container inspection data.

3. Build and start the API and web dashboard. The first build downloads the Python packages, including CPU PyTorch, and the web packages.

   ```sh
   docker compose config --quiet
   docker compose build
   docker compose up -d --wait
   docker compose ps
   ```

4. Open [the dashboard](http://127.0.0.1:8501) on the host and create an account. Both services should be healthy. Health checks use the API health endpoint and the web server without calling either provider. If either key is missing, the dashboard disables new requests and the API returns HTTP 503 for valid submissions. After configuring credentials, submit a new request to verify live access. This may consume quota. Previously failed jobs stay in history.

### Rebuild with cached Python packages

If Docker cannot reach the Python package indexes, this checkout has a local cache under `.venv/docker-wheels` for Linux x86-64 and Python 3.12. Use the command below to build the API image, then run `docker compose build dashboard` for the React app. The dashboard still needs access to the Node image and npm packages. The Python base image and Debian packages also need a connection or a cached layer.

```sh
docker buildx build --load --build-context wheelhouse=.venv/docker-wheels --build-arg OFFLINE=true -t devjay-research-app:local .
```

The cache is ignored by Git. On another host, use the normal build or supply a directory containing compatible wheels for `uv==0.13.14`, the full dependency tree in `requirements.txt` and CPU PyTorch.

## Give Jay dashboard access

Use the host's OpenSSH server. If it is missing, the host administrator must install and enable it first. Restrict SSH access to the intended private network. Do not forward the application ports on the router.

1. Each remote user keeps their own SSH private key on their own device. The administrator installs only the matching **public** key in the user's separate, non-admin SSH account. Give these accounts no access to Docker or the checkout. The person at the host can use the local URL directly.
2. For dedicated tunnel accounts, adapt this block at the end of the host's `sshd_config`. Replace the example account names. On Linux, include `AllowStreamLocalForwarding no` inside the block to disable Unix socket forwarding. Windows' built-in OpenSSH lacks that option. See [OpenSSH forwarding and session controls](https://man.openbsd.org/sshd_config.5) and [Windows server settings](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh-server-configuration).

   ```text
   Match User research-jay,research-owner
       AuthenticationMethods publickey
       PasswordAuthentication no
       AllowTcpForwarding local
       PermitOpen 127.0.0.1:8501
       AllowAgentForwarding no
       PermitTTY no
       MaxSessions 0
   ```

   Validate with `sshd -t` as the administrator before reloading SSH. Keep a separate administrator session open while testing. Verify that a tunnel account can forward only to the dashboard and cannot start a shell or SFTP session.

3. On Jay's computer, replace `HOST` with the host's private address or DNS name and run the [SSH local forward](https://man.openbsd.org/ssh.1#L). Verify the server fingerprint with the operator on first connection. A second remote user runs the same command with their own account on their own device.

   ```sh
   ssh -NT -o ExitOnForwardFailure=yes -L 127.0.0.1:8501:127.0.0.1:8501 research-jay@HOST
   ```

4. Keep the tunnel open and browse to [http://127.0.0.1:8501](http://127.0.0.1:8501). If that local port is busy, change the first `8501` in the command and the browser URL together. Press Ctrl+C to disconnect. If access is revoked, remove that user's public key and close their active tunnels.

## Runtime and data

| Component | Native Python | Shared host |
| --- | --- | --- |
| FastAPI | `python main.py` starts `api.main:app` with reload at `127.0.0.1:8000` | `python -m uvicorn api.main:app --host 0.0.0.0 --port 8000` inside the Compose network, one worker, no published API port; research endpoints require sign-in |
| Web dashboard | Vite on `http://127.0.0.1:5173` from `web/`; by default it forwards `/api/*` through the loopback-only Compose dashboard gateway at `127.0.0.1:8501`. For a native API, set `RESEARCH_API_URL=http://127.0.0.1:8000`. | Nginx serves the React app on 8080 inside Compose and is [published on loopback](https://docs.docker.com/engine/network/port-publishing/) at `127.0.0.1:8501`; FastAPI remains private on the Compose network. |
| SQLite | `sqlite:///storage/research.db` | `DATABASE_URL=sqlite:////data/sqlite/research.db` in `sqlite_data` |
| Chroma | `storage/chroma` | `CHROMA_DB_PATH=/data/chroma` in `chroma_data` |

Both services use Python 3.12 and [requirements.txt](requirements.txt). LangGraph runs the workflow, LangChain connects to Gemini and Tavily handles search. SQLite comes with Python. Chroma runs in-process and needs no server port. Its optional vector utilities download `sentence-transformers/all-MiniLM-L6-v2` on first use. Ordinary research jobs use SQLite and do not populate Chroma.

Compose fixes the internal URL and paths so native settings in `.env` cannot route writes outside the volumes. The project name `devjay-research` prefixes both volume names. New volumes start empty. Local `storage/` files are neither copied nor mounted. Keep one API instance and the same Compose project name.

## Check and maintain

Run the existing mocked suite in the built image without keys, network access or shared volumes.

```sh
docker run --rm --network none -e DATABASE_URL=sqlite:////tmp/tests.db devjay-research-app:local python -m pytest -q -p no:cacheprovider
```

- After editing keys, run `docker compose up -d --force-recreate --wait` so the API reads the updated environment. Rebuild with `docker compose build api` for API changes or `docker compose build dashboard` for web changes.
- If a search failed, select its session and click **Check current Tavily key**. The API checks [Tavily's usage endpoint](https://docs.tavily.com/documentation/api-reference/endpoint/usage) without sending a search query. A Gemini authentication failure offers **Check current Gemini key** for a model lookup. Both buttons check the current credentials and leave the original job unchanged. Submit a new request after replacing a rejected key.
- Wait for active jobs to finish before stopping the host. Background tasks run inside the API process.
- `docker compose down` stops the stack and retains the [named volumes](https://docs.docker.com/engine/storage/volumes/). Avoid `down -v` and volume pruning. Stop writes and back up both volumes before upgrades. Restart with `docker compose up -d --wait`.
