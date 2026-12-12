# Extraction executors

Extraction executors turn a downloaded file into text and structure that later steps can chunk, analyse or index. ContentFlow ships local, library-based extractors (PDF, Word, PowerPoint, Excel, CSV) that run inside the worker at no service cost, and two Azure AI extractors (Document Intelligence and Content Understanding) for OCR, layout, markdown and field extraction.

Back to the [executor reference](../07-executor-reference.md) · Related: [Choosing an extractor](../07-executor-reference.md#choosing-executors) · [Solution scenarios](../15-solution-scenarios.md)

**Contents**

- [How extractors find their input](#how-extractors-find-their-input)
- [PDF Extractor (`pdf_extractor`)](#pdf-extractor-pdf_extractor)
- [Word Extractor (`word_extractor`)](#word-extractor-word_extractor)
- [PowerPoint Extractor (`powerpoint_extractor`)](#powerpoint-extractor-powerpoint_extractor)
- [Excel Extractor (`excel_extractor`)](#excel-extractor-excel_extractor)
- [CSV Extractor (`csv_extractor`)](#csv-extractor-csv_extractor)
- [Azure Document Intelligence Extractor (`azure_document_intelligence_extractor`)](#azure-document-intelligence-extractor-azure_document_intelligence_extractor)
- [Azure Content Understanding Extractor (`azure_content_understanding_extractor`)](#azure-content-understanding-extractor-azure_content_understanding_extractor)
- [Routing mixed file types](#routing-mixed-file-types)

## How extractors find their input

Every extractor reads the file from one of two fields written by a retriever (see [Input executors](input.md)):

| Setting | Default | Meaning |
|---|---|---|
| `temp_file_path_field` | `temp_file_path` | Field holding a local file path (written by the retrievers by default). |
| `content_field` | varies | Field holding the raw bytes (written when the retriever's `include_content_bytes_as_field` is `true`). |

PDF, Word, PowerPoint, Excel, CSV and Document Intelligence try `content_field` first and fall back to `temp_file_path_field`. Content Understanding tries the temp file first. Excel and CSV default `content_field` to `content`; the others default it to empty (temp file only).

Each extractor writes one output object under its `output_field` and a few counters in `summary_data`. Downstream steps reference nested values with dot paths, for example `input_field: pdf_output.text`.

## PDF Extractor (`pdf_extractor`)

**Type:** `pdf_extractor` · **Catalog category:** `extract` · **Class:** `PDFExtractorExecutor` (ParallelExecutor) · **Source:** [pdf_extractor.py](../../contentflow-lib/contentflow/executors/pdf_extractor.py)

Extracts the embedded text layer, per-page text and (optionally) images from PDFs with PyMuPDF. Runs entirely inside the worker.

**When to use:** born-digital PDFs (reports, policies, contracts generated from Office) where speed and zero service cost matter. Not for scanned PDFs: there is no OCR, so image-only pages return empty text.

**Reads:** `data[content_field]` (bytes) or `data[temp_file_path_field]`.

**Writes:**

| Field | Content |
|---|---|
| `data.pdf_output.text` | All page text joined with `page_separator` (when `extract_text`) |
| `data.pdf_output.pages[]` | `page_number`, `width`, `height`, `text`, `char_count` (when `extract_pages`) |
| `data.pdf_output.images[]` | `page_number`, `image_index`, `width`, `height`, `format`, `data`, `encoding` (when `extract_images`) |
| `summary_data` | `pages_processed`, `images_extracted`, `extraction_status: success` |

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `content_field` | string | — | no | Field containing PDF bytes. Either this or 'temp_file_path_field' must be provided. |
| `temp_file_path_field` | string | `"temp_file_path"` | no | Field containing temp file path. Either this or 'content_field' must be provided. |
| `output_field` | string | `"pdf_output"` | no | Field to store extracted output |
| `extract_text` | boolean | `true` | no | Extract full text content from PDF |
| `extract_pages` | boolean | `true` | no | Create page-level text chunks |
| `extract_images` | boolean | `false` | no | Extract embedded images from PDF |
| `image_format` | string | `"png"` | no | Format for extracted images. Options: `png`, `jpeg`, `jpg`. |
| `image_output_mode` | string | `"base64"` | no | How to store extracted images. Options: `base64`, `bytes`. |
| `min_image_size` | integer | `100` | no | Minimum image size in pixels (width or height). Minimum: 0. |
| `page_separator` | string | `"\n\n---\n\n"` | no | Separator between pages in full text |

**Azure prerequisites:** none.

**Example — PDF to RAG-ready chunks** (verified locally against `contentflow-lib/samples/99-assets/*.pdf`)

```yaml
pipeline:
  name: pdf-to-chunks
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract_pdf
      type: pdf_extractor
      settings:
        extract_text: true
        extract_pages: true
        extract_images: false
    - id: chunk
      type: recursive_text_chunker
      settings:
        input_field: pdf_output.text
        chunk_size: 1000
        chunk_overlap: 200
        separators: ["\n\n", "\n", ". ", " "]
  execution_sequence: [retrieve, extract_pdf, chunk]
```

**Notes and gotchas**

- `page_separator` keeps its whitespace (the default joins pages with a blank line, `---` and a blank line). Escapes typed as text — `\n`, `\t` — are interpreted, so `"\n\n"` entered in the web UI is two newlines.
- Images below `min_image_size` in *both* width and height are skipped. Base64 images make items large; only enable `extract_images` when a later step needs them.
- `image_format` must be `png`, `jpeg` or `jpg`; other values fail executor creation even though option lists are not otherwise enforced.

## Word Extractor (`word_extractor`)

**Type:** `word_extractor` · **Catalog category:** `extract` · **Class:** `WordExtractorExecutor` (ParallelExecutor) · **Source:** [word_extractor.py](../../contentflow-lib/contentflow/executors/word_extractor.py)

Extracts paragraphs, tables, core properties and images from `.docx` files with python-docx.

**When to use:** Word documents where paragraph structure, styles and tables matter and OCR is not needed. Legacy `.doc` files are not supported.

**Reads:** `data[content_field]` or `data[temp_file_path_field]`.

**Writes:**

| Field | Content |
|---|---|
| `data.word_output.text` | Paragraph text joined with `paragraph_separator` (tables are **not** included) |
| `data.word_output.paragraphs[]` | `paragraph_number`, `text`, `char_count`, `style` |
| `data.word_output.tables[]` | `table_number`, `rows`, `columns`, `data` (list of rows, each a list of cell strings) |
| `data.word_output.properties` | `title`, `author`, `subject`, `keywords`, `comments`, `category`, `created`, `modified`, `last_modified_by`, `revision` |
| `data.word_output.images[]` | `image_index`, `format`, `size_bytes`, `content_type`, `data`, `encoding` |
| `summary_data` | `paragraphs_processed`, `tables_extracted`, `images_extracted`, `extraction_status` |

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `content_field` | string | — | no | Field containing Word document bytes |
| `temp_file_path_field` | string | `"temp_file_path"` | no | Field containing temp file path |
| `output_field` | string | `"word_output"` | no | Field to store extracted output |
| `extract_text` | boolean | `true` | no | Extract full text content from document |
| `extract_paragraphs` | boolean | `true` | no | Create paragraph-level text chunks |
| `extract_tables` | boolean | `true` | no | Extract tables from document |
| `extract_properties` | boolean | `false` | no | Extract document properties (author, title, etc.) |
| `extract_images` | boolean | `false` | no | Extract embedded images from document |
| `image_output_mode` | string | `"base64"` | no | How to store extracted images. Options: `base64`, `bytes`. |
| `paragraph_separator` | string | `"\n"` | no | Separator between paragraphs in full text |
| `include_empty_paragraphs` | boolean | `false` | no | Include empty paragraphs in extraction |

**Azure prerequisites:** none.

**Example — Word tables to one item per row**

```yaml
pipeline:
  name: word-table-rows
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract_word
      type: word_extractor
      settings:
        extract_tables: true
        extract_properties: true
    - id: rows
      type: table_row_splitter
      settings:
        table_field: word_output.tables
        table_format: word_tables
        has_header: true
  execution_sequence: [retrieve, extract_word, rows]
```

**Notes and gotchas**

- A file python-docx cannot open is not an error: the item is returned unchanged with `summary_data.word_extraction_status: invalid_file` and no `word_output`. Use a `condition` on the next step (`summary_data.extraction_status == 'success'`) if that matters.
- Table text is only in `tables`, not in `text`. For RAG over documents with important tables, consider Document Intelligence or Content Understanding (markdown keeps tables inline).
- Headers, footers, footnotes and text boxes are not extracted.

## PowerPoint Extractor (`powerpoint_extractor`)

**Type:** `powerpoint_extractor` · **Catalog category:** `extract` · **Class:** `PowerPointExtractorExecutor` (ParallelExecutor) · **Source:** [powerpoint_extractor.py](../../contentflow-lib/contentflow/executors/powerpoint_extractor.py)

Extracts slide text, tables, speaker notes, properties and pictures from `.pptx` files with python-pptx.

**When to use:** sales decks, training material and briefings where slide-level text and speaker notes are the content.

**Reads:** `data[content_field]` or `data[temp_file_path_field]`.

**Writes:**

| Field | Content |
|---|---|
| `data.pptx_output.text` | Slide texts joined with `slide_separator` |
| `data.pptx_output.slides[]` | `slide_number`, `text`, `char_count`, `shape_count`, `layout` (when `include_slide_layouts`), `tables` (when present) |
| `data.pptx_output.tables[]` | `slide_number`, `rows`, `columns`, `data` |
| `data.pptx_output.notes[]` | `slide_number`, `text`, `char_count` (when `extract_notes`) |
| `data.pptx_output.properties` / `images[]` | Core properties; pictures with `slide_number`, `image_index`, `format`, `size_bytes`, `content_type`, `data`, `encoding` |
| `summary_data` | `slides_processed`, `tables_extracted`, `images_extracted`, `extraction_status` |

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `content_field` | string | — | no | Field containing PowerPoint bytes |
| `temp_file_path_field` | string | `"temp_file_path"` | no | Field containing temp file path |
| `output_field` | string | `"pptx_output"` | no | Field to store extracted output |
| `extract_text` | boolean | `true` | no | Extract full text content from presentation |
| `extract_slides` | boolean | `true` | no | Create slide-level text chunks |
| `extract_tables` | boolean | `true` | no | Extract tables from slides |
| `extract_notes` | boolean | `false` | no | Extract speaker notes from slides |
| `extract_properties` | boolean | `false` | no | Extract presentation properties (author, title, etc.) |
| `extract_images` | boolean | `false` | no | Extract embedded images from slides |
| `image_output_mode` | string | `"base64"` | no | How to store extracted images. Options: `base64`, `bytes`. |
| `slide_separator` | string | `"\n\n---\n\n"` | no | Separator between slides in full text |
| `include_slide_layouts` | boolean | `false` | no | Include slide layout information in extraction |

**Azure prerequisites:** none.

**Example — slides and speaker notes, then a summary per deck**

```yaml
pipeline:
  name: deck-digest
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: extract_pptx
      type: powerpoint_extractor
      settings:
        extract_notes: true
        extract_tables: true
    - id: summarize
      type: text_summarizer
      settings:
        input_field: pptx_output.text
        summary_length: medium
        summary_style: bullet_points
  execution_sequence: [retrieve, extract_pptx, summarize]
```

**Notes and gotchas**

- Slide text comes from top-level shapes that expose text; text inside grouped shapes and table cells is not part of `text` (tables are in `tables`).
- `slide_separator` keeps its whitespace and accepts `\n`/`\t` escapes typed as text.
- Unreadable files return the item unchanged with `summary_data.pptx_extraction_status: invalid_file`.

## Excel Extractor (`excel_extractor`)

**Type:** `excel_extractor` · **Catalog category:** `extract` · **Class:** `ExcelExtractorExecutor` (ParallelExecutor) · **Source:** [excel_extractor.py](../../contentflow-lib/contentflow/executors/excel_extractor.py)

Reads `.xlsx` and `.xlsm` workbooks with openpyxl and returns sheet text, cell lists, tables, and optionally formulas, comments, images and properties.

**When to use:** spreadsheet ingestion and row-level processing (with [`table_row_splitter`](transformation.md#table-row-splitter-table_row_splitter)). For flat files use [`csv_extractor`](#csv-extractor-csv_extractor).

**Reads:** `data[content_field]` (default `content`) or `data[temp_file_path_field]`.

**Writes:**

| Field | Content |
|---|---|
| `data.excel_output.text` | Per sheet `Sheet: <name>` followed by tab-separated rows, sheets joined with `sheet_separator` |
| `data.excel_output.sheets[]` | `sheet_name`, `max_row`, `max_column`, `cell_count`, `char_count`, `cells[]` (`cell`, `value`, `row`, `column`; first 1,000 cells, `cells_truncated` beyond that) |
| `data.excel_output.tables[]` | `sheet_name`, `table_name` (defined table name or `full_sheet`), `range`, `rows`, `columns`, `data` (list of rows), `truncated_rows` / `truncated_columns` |
| `data.excel_output.formulas[]` / `comments[]` / `images[]` / `properties` | When enabled (see notes) |
| `summary_data` | `sheets_processed`, `tables_extracted`, `images_extracted`, `extraction_status` |

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `content_field` | string | `"content"` | no | Field containing Excel bytes |
| `temp_file_path_field` | string | `"temp_file_path"` | no | Field containing temp file path |
| `output_field` | string | `"excel_output"` | no | Field to store extracted output |
| `extract_text` | boolean | `true` | no | Extract full text content from all cells |
| `extract_sheets` | boolean | `true` | no | Create sheet-level data chunks |
| `extract_tables` | boolean | `true` | no | Extract tables from sheets (defined tables or data ranges) |
| `extract_properties` | boolean | `false` | no | Extract workbook properties (author, title, etc.) |
| `extract_images` | boolean | `false` | no | Extract embedded images from sheets |
| `extract_formulas` | boolean | `false` | no | Extract cell formulas in addition to values |
| `extract_comments` | boolean | `false` | no | Extract cell comments |
| `image_output_mode` | string | `"base64"` | no | How to store extracted images. Options: `base64`, `bytes`. |
| `sheet_separator` | string | `"\n\n===\n\n"` | no | Separator between sheets in full text |
| `include_empty_cells` | boolean | `false` | no | Include empty cells in extraction |
| `max_rows_per_table` | integer | `0` | no | Maximum rows to extract per table (0 = unlimited). Minimum: 0. |
| `max_columns_per_table` | integer | `0` | no | Maximum columns to extract per table (0 = unlimited). Minimum: 0. |
| `read_only` | boolean | `true` | no | Open workbook in read-only mode for better performance |
| `data_only` | boolean | `true` | no | Read cell values instead of formulas |

**Azure prerequisites:** none.

**Example — one item per spreadsheet row** (verified locally against `samples/99-assets/sample.xlsx`)

```yaml
pipeline:
  name: excel-rows
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: excel
      type: excel_extractor
      settings:
        extract_tables: true
        max_rows_per_table: 5000
    - id: rows
      type: table_row_splitter
      settings:
        table_field: excel_output.tables
        table_format: word_tables
        has_header: true
  execution_sequence: [retrieve, excel, rows]
```

**Notes and gotchas**

- With the default `read_only: true`, openpyxl does not expose defined tables, images or comments: every sheet's used range is returned as one `full_sheet` table and `images`/`comments` stay empty. Set `read_only: false` to get named tables, images and comments (higher memory use).
- `formulas` are only collected when `extract_formulas: true` **and** `data_only: false`.
- To split rows use `table_format: word_tables` (the auto-detected format treats Excel table objects as rows). Rows from all tables are concatenated and the header comes from the first table.
- Only `InvalidFileException` is treated as a soft failure (`summary_data.excel_extraction_status: invalid_file`); other errors follow normal error handling.
- `sheet_separator` keeps its whitespace and accepts `\n`/`\t` escapes typed as text.

## CSV Extractor (`csv_extractor`)

**Type:** `csv_extractor` · **Catalog category:** `extract` · **Class:** `CSVExtractorExecutor` (ParallelExecutor) · **Source:** [csv_extractor.py](../../contentflow-lib/contentflow/executors/csv_extractor.py)

Parses CSV, TSV and other delimited files into headers and header-keyed row dictionaries, with optional type inference and a plain-text rendering.

**When to use:** exports from line-of-business systems, reference lists and any delimited data you want to enrich row by row.

**Reads:** `data[content_field]` (bytes decoded with `encoding`, or a string) or the file at `data[temp_file_path_field]`.

**Writes:**

| Field | Content |
|---|---|
| `data.csv_output.headers` | Header row, or `col_0…col_n` when `has_header: false` |
| `data.csv_output.rows[]` | One dictionary per row, keyed by header |
| `data.csv_output.row_count` / `column_count` | Counts |
| `data.csv_output.text` | `header | header` table rendering (when `extract_text`) |
| `summary_data` | `rows_extracted`, `columns_detected`, `csv_extraction_status` |

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `content_field` | string | `"content"` | no | Field containing CSV bytes or string content. Either this or 'temp_file_path_field' must be provided. |
| `temp_file_path_field` | string | `"temp_file_path"` | no | Field containing the temp file path to a CSV file. Either this or 'content_field' must be provided. |
| `output_field` | string | `"csv_output"` | no | Field to store extracted CSV output |
| `delimiter` | string | `","` | no | Column delimiter character (e.g. ',' for CSV, ' ' for TSV) |
| `quotechar` | string | `"""` | no | Character used to quote fields containing the delimiter |
| `has_header` | boolean | `true` | no | Whether the first row contains column headers |
| `encoding` | string | `"utf-8"` | no | Character encoding of the CSV file. Options: `utf-8`, `utf-8-sig`, `latin-1`, `iso-8859-1`, `ascii`, `cp1252`. |
| `max_rows` | integer | `0` | no | Maximum number of data rows to extract (0 = unlimited). Minimum: 0. |
| `skip_empty_rows` | boolean | `true` | no | Skip rows where all fields are empty |
| `strip_whitespace` | boolean | `true` | no | Strip leading/trailing whitespace from cell values |
| `infer_types` | boolean | `false` | no | Attempt to infer numeric types (int/float) for cell values |
| `extract_text` | boolean | `false` | no | Produce a plain-text table representation of the CSV |

**Azure prerequisites:** none.

**Example — CSV to one item per row** (verified locally against `samples/10-table-row-splitter/sample_data.csv`)

```yaml
pipeline:
  name: csv-rows
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: csv
      type: csv_extractor
      settings:
        encoding: utf-8-sig
        infer_types: true
    - id: rows
      type: table_row_splitter
      settings:
        table_field: csv_output.rows
        table_format: list_of_dicts
        row_id_field: EmployeeID
  execution_sequence: [retrieve, csv, rows]
```

**Notes and gotchas**

- Set `delimiter: ";"` for semicolon-separated exports. For tab-separated files use `delimiter: "\t"` (a real tab or the two characters `\t`, as typed in the web UI).
- `infer_types` converts values that parse as `int`, then `float`; everything else stays a string. Dates are not parsed.
- The whole file is read into memory; use `max_rows` to cap very large exports.

## Azure Document Intelligence Extractor (`azure_document_intelligence_extractor`)

**Type:** `azure_document_intelligence_extractor` · **Catalog category:** `extract` · **Class:** `AzureDocumentIntelligenceExtractorExecutor` (ParallelExecutor) · **Source:** [azure_document_intelligence_extractor.py](../../contentflow-lib/contentflow/executors/azure_document_intelligence_extractor.py)

Sends each file to Azure AI Document Intelligence (`begin_analyze_document`) and returns text or markdown, tables, key-value pairs, figures and page text.

**When to use:** scanned or photographed documents (OCR), complex layouts, tables that must survive extraction, or prebuilt/custom Document Intelligence models (`prebuilt-invoice`, `prebuilt-receipt`, custom models). `prebuilt-layout` with `output_format: markdown` is the usual choice for RAG.

**Reads:** `data[content_field]` (bytes) or the file at `data[temp_file_path_field]`.

**Writes:**

| Field | Content |
|---|---|
| `data.doc_intell_output.text` | Service `content` (markdown or plain text per `output_format`); falls back to joined paragraphs |
| `data.doc_intell_output.tables[]` | `row_count`, `column_count`, `cells[]` (`row_index`, `column_index`, `content`, `kind`) |
| `data.doc_intell_output.key_value_pairs` | `{ "<key>": "<value>" }` (when `extract_key_value_pairs`) |
| `data.doc_intell_output.figures[]` | `id`, `page_number`, `content`, `caption` (when `extract_figures`) |
| `data.doc_intell_output.pages[]` | `page_number`, `width`, `height`, `unit`, `text` (page lines) |
| `data.doc_intell_output_full_result` | Raw service result (when `include_full_result`; large) |
| `summary_data` | `pages_analyzed`, `extraction_status` |

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `timeout_secs` (`300`), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `content_field` | string | — | no | Field containing content bytes |
| `temp_file_path_field` | string | `"temp_file_path"` | no | Field containing temp file path |
| `output_field` | string | `"doc_intell_output"` | no | Field to store extracted output |
| `model_id` | string | `"prebuilt-layout"` | no | Document Intelligence model to use |
| `extract_text` | boolean | `true` | no | Extract text content from document |
| `extract_tables` | boolean | `true` | no | Extract tables from document |
| `extract_key_value_pairs` | boolean | `false` | no | Extract key-value pairs from document |
| `extract_figures` | boolean | `true` | no | Extract figures from document |
| `pages` | string | — | no | Page range to analyze (e.g., '1-3,5') |
| `locale` | string | — | no | Document locale (e.g., 'en-US') |
| `doc_intel_features` | array | — | no | Additional Document Intelligence features to extract (e.g. ocrHighResolution, formulas), as a list or comma-separated text |
| `output_format` | string | `"markdown"` | no | Format of extracted content. Options: `markdown`, `text`. |
| `include_full_result` | boolean | `false` | no | Include full raw result from document intelligence service. Useful for debugging. |
| `doc_intelligence_endpoint` | string | `"https://<your-resource>.cognitiveservices.azure.com/"` | **yes** | Azure Document Intelligence service endpoint |
| `doc_intelligence_credential_type` | string | `"default_azure_credential"` | no | Azure Document Intelligence service credential type. Valid values are ['default_azure_credential' or 'azure_key_credential']. Options: `default_azure_credential`, `azure_key_credential`. |
| `doc_intelligence_credential_key` | string | — | no | Azure Document Intelligence service credential key. Required if using 'azure_key_credential'. |

**Azure prerequisites**

- A Document Intelligence endpoint. The Foundry (AI Services) account that ContentFlow deploys also serves Document Intelligence at `https://<foundry-account>.cognitiveservices.azure.com/`, and the workload identity already holds **Azure AI User** on it. For a separate Document Intelligence resource, grant **Cognitive Services User** to the workload identity and, in private mode, add a private endpoint.
- There is no environment-variable default for this endpoint; set `doc_intelligence_endpoint` explicitly (or reference an environment variable you add to the container apps).

**Example — OCR and layout to markdown, then chunking**

```yaml
pipeline:
  name: scanned-contracts-to-chunks
  executors:
    - id: discover
      type: azure_blob_input_discovery
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: contracts
        file_extensions: ".pdf,.tif,.png"
    - id: retrieve
      type: azure_blob_content_retriever
      settings:
        temp_folder: /tmp/contentflow
    - id: layout
      type: azure_document_intelligence_extractor
      settings:
        doc_intelligence_endpoint: "https://<foundry-account>.cognitiveservices.azure.com/"
        doc_intelligence_credential_type: default_azure_credential
        model_id: prebuilt-layout
        output_format: markdown
        doc_intel_features: "ocrHighResolution,keyValuePairs"
        extract_key_value_pairs: true
        max_concurrent: 4
    - id: chunk
      type: recursive_text_chunker
      settings:
        input_field: doc_intell_output.text
        chunk_size: 1500
        chunk_overlap: 200
  execution_sequence: [discover, retrieve, layout, chunk]
```

**Notes and gotchas**

- **Prefer managed identity.** For key authentication set `doc_intelligence_credential_type: azure_key_credential` and `doc_intelligence_credential_key: "${keyvault:<secret-name>}"`; executor creation fails if the key is missing.
- `doc_intel_features` is a YAML list or comma-separated text of Document Intelligence add-on features (for example `ocrHighResolution`, `keyValuePairs`, `languages`, `formulas`, `barcodes`). Key-value pairs from `prebuilt-layout` require the `keyValuePairs` feature.
- `pages` takes the service syntax (`1-3,5`); `locale` is a BCP-47 hint such as `en-US`.
- The whole file is read into memory and sent in the request; Document Intelligence [service limits](https://learn.microsoft.com/azure/ai-services/document-intelligence/service-limits) on file size, pages and transactions per second apply. Size `max_concurrent` to your tier.

## Azure Content Understanding Extractor (`azure_content_understanding_extractor`)

**Type:** `azure_content_understanding_extractor` · **Catalog category:** `extract` · **Class:** `AzureContentUnderstandingExtractorExecutor` (ParallelExecutor) · **Source:** [azure_content_understanding_extractor.py](../../contentflow-lib/contentflow/executors/azure_content_understanding_extractor.py)

Calls the Azure AI Content Understanding `analyzeBinary` API on the Foundry resource, polls until the analysis completes, and stores the complete analysis result. Optionally downloads figure images.

**When to use:** RAG-optimised markdown (`prebuilt-documentSearch`), field extraction with prebuilt analyzers (invoices, receipts, ID documents, tax forms, contracts) or your own custom analyzers, and multimodal content. Content Understanding uses generative models behind the scenes, so it handles varied layouts with less tuning than template-based models.

**Reads:** `data[temp_file_path_field]` first; otherwise `data[content_field]` bytes (written to a temporary file for the call).

**Writes:**

| Field | Content |
|---|---|
| `data.<output_field>` (default `content_understanding_result`) | The full service response: `id`, `status`, and `result` with `analyzerId`, `contents[]` (each with `markdown`, `fields`, `pages`, `tables`, `figures`, … depending on analyzer) |
| `data.<figures_output_field>` | When `retrieve_figures`: list of `id`, `bytes`, `content_type` (`image/png`) and figure metadata (`boundingRegions`, `source`, `span`, `caption`, `description`, `elements`) |
| `summary_data` | `extraction_status`, `analyzer_id` |

**Common settings** ([semantics](../07-executor-reference.md#common-settings)): `enabled` (`true`), `condition`, `fail_pipeline_on_error` (`true`), `debug_mode` (`false`). **Concurrency:** `max_concurrent` (`3`, 1–10), `continue_on_error` (`true`).

| Setting | Type | Default | Required | Description |
|---|---|---|---|---|
| `content_field` | string | — | no | Field containing content bytes |
| `temp_file_path_field` | string | `"temp_file_path"` | no | Field containing temp file path |
| `output_field` | string | `"content_understanding_result"` | no | Field to store extracted output |
| `analyzer_id` | string | `"prebuilt-documentSearch"` | no | Content Understanding analyzer to use. Any of the pre-built analyzers or custom analyzers. See https://learn.microsoft.com/en-us/azure/ai-services/content-understanding/concepts/analyzer-reference for more details. |
| `retrieve_figures` | boolean | `false` | no | Whether to retrieve figures (images) from the document when using an analyzer that supports figure extraction. Note that this may increase execution time and cost. |
| `figures_output_field` | string | `"figures"` | no | Field to store extracted figures if Retrieve Figures is enabled. Each figure will be stored as a dictionary with keys such as 'id', 'bytes', 'content_type', and any metadata returned by the service. |
| `content_understanding_endpoint` | string | — | no | Content Understanding (Foundry) endpoint, e.g. https://<foundry-resource>.services.ai.azure.com/. Leave empty to use the deployment's default endpoint (AZURE_CONTENT_UNDERSTANDING_ENDPOINT). |
| `content_understanding_credential_type` | string | `"default_azure_credential"` | no | Credential type. Valid values: 'default_azure_credential' (managed identity, recommended) or 'azure_key_credential' (subscription key; 'subscription_key' is accepted as an alias). Options: `default_azure_credential`, `azure_key_credential`, `subscription_key`. |
| `content_understanding_subscription_key` | string | — | no | Subscription key. Required if using 'subscription_key' credential type. |
| `content_understanding_api_version` | string | `"2025-11-01"` | no | Content Understanding API version |
| `content_understanding_timeout` | integer | `180` | no | Timeout in seconds for one analysis (submission and polling) |
| `content_understanding_polling_interval` | integer | `2` | no | Seconds between polling for result for long-running operations |
| `content_understanding_max_retries` | integer | `3` | no | Maximum number of retries for transient failures |
| `content_understanding_retry_backoff_factor` | number | `2.0` | no | Backoff factor for retry delays |
| `content_understanding_model_mappings` | string | — | no | Optional JSON object mapping model names or prebuilt analyzer aliases to deployment names, merged over the deployment defaults. Defaults map gpt-5.2 (completion) and text-embedding-3-large (embedding), and the prebuilt-analyzer-completion, prebuilt-analyzer-completion-mini and prebuilt-analyzer-embedding aliases (configurable per deployment via AZURE_CONTENT_UNDERSTANDING_* settings). Mappings to retired models are ignored. |
| `update_resource_defaults` | boolean | `false` | no | Write the model deployment mappings as the Content Understanding resource's defaults (affects every user of the resource). When off (default), the mappings are sent with each analysis request and the resource is not changed. |

**Endpoint and model defaults:** the endpoint resolves from `content_understanding_endpoint`, then the `AZURE_CONTENT_UNDERSTANDING_ENDPOINT` environment variable, which a ContentFlow deployment sets to `https://<foundry-account>.services.ai.azure.com/`. Values containing `<` (placeholders) are ignored. Model deployment mappings start from `gpt-5.2` (completion) and `text-embedding-3-large` (embedding), overridable per deployment with `AZURE_CONTENT_UNDERSTANDING_COMPLETION_MODEL/_DEPLOYMENT` and `AZURE_CONTENT_UNDERSTANDING_EMBEDDING_MODEL/_DEPLOYMENT`, and per executor with `content_understanding_model_mappings`. Mappings to retired deployments are dropped.

**Azure prerequisites:** a Foundry (AI Services) resource with Content Understanding and the completion and embedding model deployments above. The workload identity needs **Azure AI User** (granted by the ContentFlow deployment on its own Foundry account) or Cognitive Services User on another resource.

**Example — RAG markdown, then chunks**

```yaml
pipeline:
  name: cu-document-search
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: analyze
      type: azure_content_understanding_extractor
      settings:
        analyzer_id: prebuilt-documentSearch
        content_understanding_timeout: 300
        max_concurrent: 3
    - id: to_markdown
      type: field_mapper
      settings:
        mappings: |-
          { "content_understanding_result.result.contents.markdown": "markdown" }
        list_handling: concatenate
        copy_mode: copy
    - id: chunk
      type: recursive_text_chunker
      settings:
        input_field: markdown
        chunk_size: 1500
        chunk_overlap: 200
  execution_sequence: [retrieve, analyze, to_markdown, chunk]
```

**Example — invoice fields**

```yaml
pipeline:
  name: cu-invoices
  executors:
    - id: retrieve
      type: content_retriever
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        temp_folder: /tmp/contentflow
    - id: invoice
      type: azure_content_understanding_extractor
      settings:
        analyzer_id: prebuilt-invoice
        output_field: invoice_result
    - id: fields
      type: field_mapper
      settings:
        mappings: |-
          { "invoice_result.result.contents.fields": "invoice_fields" }
        list_handling: first
        copy_mode: copy
  execution_sequence: [retrieve, invoice, fields]
```

Commonly used analyzer IDs (see [prebuilt analyzers](https://learn.microsoft.com/azure/ai-services/content-understanding/concepts/prebuilt-analyzers) for the full list and the [analyzer reference](https://learn.microsoft.com/azure/ai-services/content-understanding/concepts/analyzer-reference) for custom analyzers): `prebuilt-documentSearch`, `prebuilt-layout`, `prebuilt-read`, `prebuilt-imageSearch`, `prebuilt-audioSearch`, `prebuilt-videoSearch`, `prebuilt-invoice`, `prebuilt-receipt`, `prebuilt-idDocument`, `prebuilt-contract`, `prebuilt-tax.us.w2`, plus any custom analyzer ID you create on the resource.

**Notes and gotchas**

- **Timeouts.** `content_understanding_timeout` (default 180 s) is the maximum time to wait for one analysis, including polling. Long documents and video need more; raise it (for example to 300–900). The per-item `timeout_secs` from `ParallelExecutor` is not in this executor's catalog entry, so the code default of 300 s applies unless you add it to `settings`.
- **Key authentication.** Use `content_understanding_credential_type: azure_key_credential` (or its alias `subscription_key`) with `content_understanding_subscription_key: "${keyvault:<secret-name>}"`. Managed identity is recommended.
- **Model deployments without side effects.** By default the model deployment mappings are sent with every analysis request (`:analyze` with the file as base64 `data` and `modelDeployments`), so the Content Understanding resource's own defaults are left untouched — safe on a Foundry resource shared with other teams. With `update_resource_defaults: true` the executor instead writes the mappings as the resource defaults (`PATCH /contentunderstanding/defaults`, affecting every user of the resource) and uploads files with `:analyzeBinary`, which avoids the base64 overhead for very large files.
- The Microsoft Entra token is renewed automatically five minutes before it expires, so long runs keep working.
- URL input (`data.url`) is not supported despite older sample docs; supply a file.
- The output is the raw service JSON. Use [`field_mapper`](transformation.md#field-mapper-field_mapper) to pull `markdown` or `fields` into flat fields before chunking or indexing.

## Routing mixed file types

Use `condition` on each extractor so one pipeline handles mixed containers. Conditions are evaluated against the item (`id.*`, `data.*`, `summary_data.*`); items that do not match pass through unchanged.

```yaml
pipeline:
  name: mixed-office-extraction
  executors:
    - id: discover
      type: azure_blob_input_discovery
      settings:
        blob_storage_account: "${BLOB_STORAGE_ACCOUNT_NAME}"
        blob_container_name: "${BLOB_STORAGE_CONTAINER_NAME}"
        file_extensions: ".pdf,.docx,.pptx"
    - id: retrieve
      type: azure_blob_content_retriever
      settings:
        temp_folder: /tmp/contentflow
    - id: pdf
      type: pdf_extractor
      settings:
        condition: "id.filename ends_with '.pdf'"
        output_field: extracted
    - id: word
      type: word_extractor
      settings:
        condition: "id.filename ends_with '.docx'"
        output_field: extracted
    - id: slides
      type: powerpoint_extractor
      settings:
        condition: "id.filename ends_with '.pptx'"
        output_field: extracted
    - id: chunk
      type: recursive_text_chunker
      settings:
        input_field: extracted.text
  execution_sequence: [discover, retrieve, pdf, word, slides, chunk]
```

Writing every extractor's result to the same `output_field` (`extracted`) gives downstream steps one stable path. For branch-based routing with edges, see [Pipeline authoring](../06-pipeline-authoring.md).
