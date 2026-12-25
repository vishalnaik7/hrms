# Phase 19 Batch 4 — Integration report

None of the five Batch 4 modules is connected to a live third-party service. The table below states what each one actually does today. A module's status is never raised because of a simulated or assumed connection.

| Module | External party | What exists | Live integration status |
|---|---|---|---|
| Two-step verification | Authenticator apps (any RFC 6238 app) | Standard TOTP. The QR code is generated on the server with `segno` (pure Python, BSD-3). No external service is called. | **Not applicable.** TOTP needs no provider. |
| Bank salary file | The company's bank | Configurable delimited layouts built from a field whitelist. A file is generated after maker-checker approval, then downloaded and uploaded by the company. | **No bank connection, by design.** No bank-specific layout (for example a particular Indian bank's bulk format) has been verified against that bank's specification. The system never initiates a transfer. |
| GL journal export | Accounting system (Tally, Zoho Books, SAP and others) | A CSV journal with the account codes the company maps. | **No accounting system connected.** Import into a specific product has not been tested. |
| Expense OCR | OCR provider (for example AWS Textract, Google Document AI, Azure Form Recognizer) | Provider adapter interface `ReceiptReader`. Built-in `pdf_text` reads the text layer of PDF receipts locally (pypdf), with per-field confidence. `none` is the adapter used for images. | **Live OCR: BLOCKED.** No provider is contracted and no credentials exist. `RECEIPT_OCR_PROVIDER=none`, so image receipts are stored with status `ocr_unavailable` and typed in by the employee. Any other value is refused (`ocr_provider_unavailable`) rather than simulated. Local PDF text extraction is not OCR and is not described as such. |
| Mileage | Maps or distance service | None. Distance is entered by the employee; evidence can be attached. | **No distance service connected.** None is used, and no location is collected. |

## To unblock live OCR

1. Choose a provider and sign its data-processing terms. Receipts contain personal data.
2. Implement a `ReceiptReader` for the provider in `app/services/receipt_ocr_service.py`. It must:
   - map the provider's fields and confidences into `Extraction.fields`;
   - keep the status `extracted` (never `confirmed`).
3. Add the credentials through the secrets mechanism (never in code), register the adapter name in `reader_for`, and set `RECEIPT_OCR_PROVIDER`.
4. Verify with real receipts in a non-production environment, and record the results.

Until all four steps are done, the module stays **PARTIAL (live OCR BLOCKED)**.

## Dependency added

`segno>=1.6,<2` was added to `backend/requirements.txt` to render QR codes. It is pure Python with no network access. It is installed in the local venv and in the rebuilt backend image.
