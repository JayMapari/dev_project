Optional private font mount for PDF rendering.

To embed Times New Roman in generated PDFs, set `PAPER_FONT_HOST_DIR` in the root
`.env` to a host directory containing `times.ttf`, `timesbd.ttf`, `timesi.ttf`
and `timesbi.ttf` (for example, `C:/Windows/Fonts`). These licensed font files
are not included in the repository. Without them the API uses Liberation Serif,
which has Times-compatible metrics and is installed in the API image.
