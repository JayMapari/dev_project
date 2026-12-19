# Module 06.1 — Isolated TeX Live compiler

The worker runs the existing Module 06 PDFCompiler in a small Linux container. Module 04 renders the document in the application process; ContainerPDFCompiler verifies that signed render, checks authorized assets, sends it over the private Compose network, and returns the same CompilationResult contract. The worker verifies the render signature again and invokes PDFCompiler; it does not contain a second LaTeX compiler implementation.

~~~text
Module 04 render → ContainerPDFCompiler → authenticated private HTTP
                                            ↓
                              TeX Live worker → Module 06 PDFCompiler
                                            ↓
                     bounded temporary PDF → signed response → caller
~~~

The compiler is an opt-in Compose profile, so the current research services keep their existing startup behavior. The worker has no published host port and joins only document_compiler_internal (internal: true). The API keeps its existing networks and receives one additional internal-network attachment.

## Included TeX packages and limits

The image installs Debian Bookworm TeX Live packages at fixed versions with --no-install-recommends: texlive-latex-base, texlive-latex-recommended, texlive-fonts-recommended, texlive-publishers (provides IEEEtran.cls), and lmodern. These cover the bundled article/report classes, geometry, graphics, array/booktabs, bundled Times/Helvetica/Latin Modern font choices, and IEEEtran. Debian lists IEEEtran.cls in [texlive-publishers](https://packages.debian.org/bookworm/all/texlive-publishers/filelist). Python dependencies in docker/document-compiler/requirements.txt are pinned; the base is Python 3.12 on Debian Bookworm.

Compilation uses Module 06's pdflatex backend with -no-shell-escape, at most three passes, a 90-second default process timeout, 2 MB source, 20 MB per asset, 30 MB PDF, and 1 MB logs. The service accepts one compilation at a time. Compose caps the worker to 1 CPU, 1 GiB memory, and 64 processes. It runs as UID/GID 10002, read-only except for a 512 MiB /tmp tmpfs mounted noexec,nosuid,nodev, with all Linux capabilities dropped and no-new-privileges.

There is no TeX package manager in the runtime flow. TeX packages are installed at image build; compilation cannot fetch packages or contact external networks. The compiler process receives no application database, provider credentials, resource volume, Docker socket, or durable artifact mount. Source, staged authorized assets, logs, and intermediate output live in private temporary directories and are removed after compilation. Only the validated PDF bytes return to the caller.

## Local development

The existing Module 06 PDFCompiler remains available for local Windows development with MiKTeX or TeX Live installed and its compiler executable on PATH. It disables MiKTeX package installation and shell escape. Use the Docker profile below when checking Linux-specific behavior; no host TeX installation is needed for that path. The worker port is intentionally not published to the host, so run the verification command through the API container.

## Configure and start

Create two separate random values of at least 32 characters and set these in the root .env:

~~~dotenv
DOCUMENT_COMPILER_URL=http://document-compiler:8080
DOCUMENT_COMPILER_TOKEN=<random-private-token>
DOCUMENT_RENDER_SIGNING_KEY=<different-random-private-key>
DOCUMENT_COMPILER_TIMEOUT_SECONDS=90
~~~

For PowerShell, generate each value with python -c "import secrets; print(secrets.token_urlsafe(48))". Keep both secrets private. The render signing key must be identical in the API and worker containers so Module 04 render signatures remain verifiable across the process boundary. The bearer token authenticates the API-to-worker call; request and response bodies are also HMAC-SHA256 signed with that token. Health responses never include secrets.

Build and start the API plus the optional worker:

~~~powershell
docker compose --profile documents up -d --build api document-compiler
docker compose ps
~~~

The worker remains internal to Compose; do not add a ports mapping. Existing dashboard, postgres, SQLite, ChromaDB, and resource storage configuration is unchanged. To stop only the worker, run docker compose stop document-compiler.

## Use Module 06 from the application

~~~python
import os
from document_generation.compilation import ContainerPDFCompiler

compiler = ContainerPDFCompiler(os.environ["DOCUMENT_COMPILER_URL"])
result = compiler.compile_document(rendered_document, authorized_assets=authorized_assets)
if result.status == "succeeded":
    pdf_bytes = result.artifact_bytes
~~~

The caller still owns persistence, access control, retention, and download behavior. ContainerPDFCompiler rejects unsigned or modified Module 04 renders before sending them. It stages only assets already authorized by Module 06 configuration. The worker accepts only JSON at its private /compile route and returns bounded structured errors; /health reports readiness and compiler availability only.

To compile all four bundled templates through the live worker from the API container:

~~~powershell
docker compose exec api python scripts/verify_container_compiler.py
~~~

This command checks the real container path, TeX Live, package availability, and PDF parsing. It should report one PDF result per template.

## Future AWS deployment

For AWS, build and scan this Linux worker image in CI, pin the resulting image digest for each release, and run it as a private task reachable only from the application task. Store the two secrets in AWS Secrets Manager or Parameter Store and inject them at runtime; do not bake them into the image. Keep outbound networking denied, preserve task CPU/memory limits, and store returned PDFs only in the application's private artifact store. This module does not deploy AWS resources or implement artifact persistence.

## Known limitations

- This worker has no public or host-published endpoint. Its HTTP transport is plain HTTP inside the isolated Docker network, authenticated with a strong shared secret; do not connect untrusted containers to that network. For a future cross-host AWS deployment, use TLS between the application and compiler tasks.
- ContainerPDFCompiler is an opt-in caller for the independent Module 06 pipeline. Existing research-paper endpoints are not changed or redirected to it.
- If the API client times out, the worker may finish the already accepted compile before it accepts another job; the one-slot worker bounds this behavior but does not cancel work over HTTP.
- The base image uses the maintained python:3.12-slim-bookworm tag; production release pipelines should record and pin its reviewed manifest digest in addition to the exact TeX and Python package versions.
- Container compilation was not verified in this environment because the Docker engine is inaccessible. See the verification report from this task for the exact error.
