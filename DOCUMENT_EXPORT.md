# Research document PDF export

The authenticated export path reuses the existing document modules:

`saved research session → Document schema adapter → template-compatible skill → DocumentPlanningAgent → DocumentTemplateRenderer → ContainerPDFCompiler → PDFQualityValidator → PDF response`

The API loads a session using the authenticated owner's ID. Its source references and research content are copied from the saved report. The selected bundled template determines the compatible document type, skill and formatting. The planner may organize the document, but the renderer checks that every original content block and section is retained.

## Start the services

Set `DOCUMENT_COMPILER_TOKEN` and `DOCUMENT_RENDER_SIGNING_KEY` in the root `.env` to independent random secrets of at least 32 characters. The signing key must be identical in the API and compiler containers; Compose passes both from the same variables. Do not commit the `.env` file. Compose uses the internal URL `http://document-compiler:8080` by default.

```powershell
docker compose --profile documents up -d --build --wait api dashboard document-compiler
```

The compiler only joins the internal `document_compiler_internal` network. It runs as a non-root user with its existing resource limits and no host Docker socket. If the compiler is not ready, API export returns a safe `503`; it never falls back to a local TeX installation. The API also requires its existing Gemini configuration for planning.

## API

`POST /research/{research_id}/document/pdf`

Request JSON:

```json
{"template_id":"ieee-conference"}
```

Supported template IDs are `general-research-paper`, `ieee-conference`, `technical-report`, and `literature-review`. The route requires the existing authenticated session cookie and checks research-session ownership. A successful response is an `application/pdf` body with `Content-Disposition: inline` and a bounded base64url `X-Document-Validation` response header. The dashboard uses that same PDF blob for preview and download and shows any quality warnings.

The existing `/research/{research_id}/paper.pdf` ReportLab export remains available independently.

Common errors: `404` for missing or non-owned research; `409` if research is not complete; `422` for incompatible source content, planning/rendering errors or failed quality validation; `503` if Gemini, validation dependencies or the isolated compiler is unavailable; `504` for a planning or compilation timeout.

## Limitations

- The document planner uses the existing Gemini provider. Its key is never returned by this feature, but generation may incur usage under the configured Gemini account.
- IEEE output uses the bundled IEEEtran template. This integration does not claim IEEE publication compliance; inspect the generated PDF and follow the target venue's current instructions.
- Compiler output uses TeX Live packages under their respective upstream licenses. Review those notices and any font redistribution terms before distributing a built image. Times New Roman is not bundled; the existing renderer uses its metrically compatible fallback unless separately licensed font files are mounted.
- Quality validation is deterministic and includes heuristic layout warnings; a warning does not establish factual accuracy.
