# check_decisions.py

`python scripts/check_decisions.py --dir <records folder> [flags]`: Python 3.9+, standard library only. Exit status 0 clean (warnings may print), 1 errors, 2 usage error.

## Checks
- File names match `<prefix><digits><separator><slug>.md` with exactly `--width` digits; other `.md` files are ignored only if listed in `--ignore-files` (default README.md, AGENTS.md, open-questions.md, _template.md), otherwise they produce a warning.
- Unique ids; the front-matter `id` equals the id in the file name (`D12` and `D012` are the same id).
- Required fields (`--fields`), allowed statuses (`--statuses`), ISO date in `--date-field` once past `proposed`, required `##` sections (`--sections`).
- Links: every id in a link field exists and is not the record itself; pairs given in `--link-pairs` are two-way; status `superseded` needs `superseded-by` and vice versa; `amended` likewise.
- `affects` paths (relative to `--root`, globs allowed) exist.
- Warning for gaps in the id sequence.

## Immutability (`--immutable`)
Reads each record from `--baseline` (default `HEAD`) through git. For every record whose baseline status was past `proposed`:
- the record file must still exist;
- the status may only move as allowed by the table in `record-format.md`;
- the body must be unchanged (whitespace at line ends ignored); pass `--allow-edit ID` for a deliberate typo fix;
- front-matter fields other than `status`, `related` and the back-link fields must be unchanged; back-link and `related` lists may only grow.
Without git or without the baseline ref the check prints "skipped" and does not fail.

## Index
The index (`--index-file`, default README.md, columns `--index-columns`) is generated from the records. `--write` rewrites it; without `--write` a stale or missing index is an error, so a hook can keep it current. `--no-index` turns this off.

## Typical adapter command
`python <skill>/scripts/check_decisions.py --dir <records folder> --prefix <P> --width <N> --immutable --write`
