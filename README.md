# ICD-11 CLI Explorer

A terminal interface for searching and browsing the WHO ICD-11
Mortality and Morbidity Statistics (MMS) classification.

The project uses a local SQLite database, so searches work offline after
installation. It supports live search, keyboard navigation, entity details,
hierarchy browsing, parent and child lookup, and tree views.

> [!IMPORTANT]
> ICD-11 classification content is © World Health Organization (WHO) and is
> licensed separately under CC BY-ND 3.0 IGO. This project is independent and
> is not affiliated with or endorsed by WHO. See
> [WHO-LICENSE.md](WHO-LICENSE.md) before redistributing the database.

## Included data

- Classification: ICD-11 MMS
- Release: 2026-01
- Language: English
- Source: [WHO ICD-11](https://icd.who.int/browse/2026-01/mms/en)
- Local database: `icd11_mms.db`

The included database preserves ICD-11 codes, titles, and WHO URIs. Any
application-specific schema fields or interface behavior are additions from
this project and do not originate from WHO.

## Requirements

- Python 3.10 or newer
- [`rich`](https://github.com/Textualize/rich)
- A terminal with curses support

Install the Python dependency:

```sh
python3 -m pip install rich
```

## Usage

Start the interactive live search:

```sh
python3 icd11.py
```

Search directly:

```sh
python3 icd11.py diabetes
python3 icd11.py 5A11
```

Explore relationships and statistics:

```sh
python3 icd11.py children 5A11
python3 icd11.py parents 5A11
python3 icd11.py tree 5A11 --depth 3
python3 icd11.py stats
```

Interactive controls:

- `↑` / `↓`: move through results
- `Page Up` / `Page Down`: move one page
- `Home` / `End`: jump to the first or last result
- `Enter`: open the selected result
- `Esc`: clear the search or return

## Optional shell alias

Add this to `~/.zprofile` or `~/.zshrc`, replacing the path if needed:

```sh
alias icd="python3 ~/icd/icd11.py"
```

Reload the shell configuration:

```sh
source ~/.zprofile
```

Then run:

```sh
icd
icd diabetes
icd stats
```

## Database generation

`icd11_to_sql.py` builds the SQLite database from a locally running WHO
ICD API instance. Its configured release is `2026-01`.

Database generation is not required when `icd11_mms.db` is already present.

## Licensing and attribution

The source code and ICD-11 data are separate works and may have different
license terms.

ICD-11 content is licensed under the
[Creative Commons Attribution-NoDerivatives 3.0 IGO license](https://creativecommons.org/licenses/by-nd/3.0/igo/).
The complete WHO terms are available in the
[WHO digital classifications license agreement](https://icd.who.int/en/docs/ICD11-license.pdf).

Required attribution:

> International Classification of Diseases, Eleventh Revision (ICD-11),
> World Health Organization (WHO), 2019. Licensed under CC BY-ND 3.0 IGO.

See [WHO-LICENSE.md](WHO-LICENSE.md) for the project’s complete ICD-11 data
notice. Do not use the WHO name or emblem to imply endorsement.

No license is granted for this project’s source code unless a separate
source-code license file is included.

## Medical disclaimer

This tool is for classification lookup and informational use. It does not
provide medical advice, diagnosis, treatment recommendations, or billing
guidance. Verify coding decisions against applicable official requirements
and current WHO materials.
