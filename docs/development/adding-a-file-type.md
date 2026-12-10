# Adding a file type

Say you want to accept `.rtf`.

```mermaid
flowchart TD
    A["1. Check Docling supports it<br/>or write a conversion step"] --> B["2. Add extension and signature rule<br/>to intake validation"]
    B --> C["3. Route it in the worker"]
    C --> D["4. Screening and chunking need no change"]
    D --> E["5. Tests with hostile files"]
    E --> F["6. Dashboard and docs"]
```

## Steps

1. **Can it be converted?** Docling handles many formats natively. If yours is not, add a conversion step inside the existing ingestion class that produces a format Docling reads. Do not add a parallel pipeline.
2. **Intake validation.** Add the extension to the allow list and a **signature rule** (magic bytes, or a structural check such as an OOXML ZIP layout), in both places that check uploads: the admin API's `UploadValidator` (`KNOWLEDGE_POLICY` and its signature sniffing) and the worker's `SourceConverter.EXTENSIONS` and `_check_content`. The extension and the signature must agree, or the upload is refused with `415`. Never accept formats that can carry script (SVG) or are executable.
3. **Worker routing.** Map the type to its conversion in `SourceProcessor` (`scb_worker/processing/processor.py`). Keep headings, page or sheet locations and tables in the output, because the chunker and the citations use them.
4. **Everything after conversion is shared.** Chunking, screening, embedding and review need no change.
5. **Tests.** Cover a good file, an empty file, a corrupt file, a huge file, a password-protected file, a file with the wrong extension, a zip-bomb-like file, and a file whose signature lies. Each must either ingest or fail with a clear reason and must never crash the worker.
6. **Docs and UI.** Update [Supported formats](../knowledge/formats.md), the upload hint text in the dashboard, and the allowed list in the [Admin API](../admin-api.md) upload rules.

## Size and safety

- Keep the 1 GB upload limit. Validation must stream from the staged file (see `UploadValidator` in `api/src/scb_api/admin/security/uploads.py`): read the first few KB for signatures and never load the whole file into memory.
- Respect worker memory limits. A converter that loads a whole file into memory needs a guard.
- Run everything offline: models are baked into the image at build time (`scb-worker download-models`).
