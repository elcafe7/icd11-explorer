# ICD-11 web explorer

This directory is the source snapshot of the browser explorer.

- `index.html` is the single-page interface.
- `search.php` provides the read-only JSON search API.
- `icd11_mms.db` is the SQLite database required by that API.
- `manifest.json` records the data provenance and hashes.

Deploy these four application files together to the web root. The PHP API
loads the database from its own directory. WHO classification attribution and
licensing are in the repository-root `WHO-LICENSE.md`.
