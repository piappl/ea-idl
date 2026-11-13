# EA XMI 2.1

`eaidl export-notes` and `import-notes` also work on an XMI 2.1 file exported by Enterprise Architect, so notes can
be edited without the `.qea`. Other `eaidl` commands still need a `.qea`.

## Usage

Point `database_url` at the XMI file, as `xmi://PATH` or as a plain path ending in `.xmi`:

```yaml
database_url: xmi://model/core.xmi
root_packages: [core]
```

```bash
uv run eaidl export-notes --config xmi.yaml --output notes.yaml
uv run eaidl import-notes --config xmi.yaml --input notes.yaml                # dry run
uv run eaidl import-notes --config xmi.yaml --input notes.yaml --no-dry-run   # writes core.notes-imported.xmi
uv run eaidl import-notes ... --no-dry-run --output patched.xmi               # explicit output file
uv run eaidl import-notes ... --no-dry-run --in-place                         # rewrite core.xmi
```

The source file is never changed unless you pass `--in-place`. If the default output `<stem>.notes-imported.xmi`
already exists, the import refuses; remove it, or pass `--output` or `--in-place`. Then import the written file into
EA.

`scripts/ea_xmi.sh` drives EA through its COM API (natively on Windows, through Wine elsewhere):
`export` writes a package as XMI 2.1, `import` reads an XMI file back into a model, and `tree` lists the packages
with their GUIDs.

## Two flows

- **Patch the original export.** Export XMI from EA, export notes, edit, import into the same XMI, import the result
  into EA.
- **Apply to a fresh export.** The model moved on while the notes were being edited: export a new XMI and import the
  notes file into it. Notes match by GUID, so this works even though EA renumbers ids on every import. A note edited
  in the notes file that also changed in EA since the export is skipped as a checksum mismatch and keeps EA's value;
  a note not edited in the file is left alone; all other edits are applied. `--strict` refuses the whole import
  instead of skipping a mismatch.

## What is written

Only element notes and attribute notes (package, class, attribute and Note-object notes as `export-notes` lists
them). Anything else in the file is left byte-for-byte as EA wrote it: a write replaces only the changed note values,
using EA's own escaping and encoding. Every write is re-read and checked before it replaces the output; on any
difference nothing is written.

Relations leaving the exported package (e.g. a generalization to a class outside it) are ignored when reading.

### Confirmed against EA 16.1

An edited export of `core` from `tests/data/nafv4.qea` was imported into EA 16.1 (build 1628) with
`scripts/ea_xmi.sh import`. `eacore diff` then showed EA's usual import changes plus exactly the edited notes, all
stored with `\r\n` newlines. The edits were a class note, an attribute note, a linked and an unlinked Note, a package
note added where there was none, and a note cleared to empty. They included lists, quotes and Polish letters.

- A package note written to `documentation` on the package element's `<properties>` is stored in both the package's
  object row and `t_package`.
- A note cleared to empty is written as `documentation=""` (EA itself omits the attribute); EA stores it as empty.

### Not yet confirmed

- Exports from EA 15. Builds 1500–1599 are accepted as provisional; the check above has to be repeated with one.
- Notes read from XMI have `\r\n` newlines, as EA stores them in a `.qea`; `import-notes` writes `\r\n` too. A note
  that a `.qea` holds with bare `\n` newlines (e.g. one written by an older `import-notes`) gets a different checksum
  when the same model is read from XMI, so an edit to it in a notes file exported from that `.qea` reports a checksum
  mismatch against the XMI.
- Quotes are written as typed; EA 16.1 stored them that way, but whether EA writes some of them as entities in its own
  edits has not been observed. Text a reviewer did not edit is kept as stored.

## Exporter gate

The file's `exporterID` (EA build) decides whether writes are allowed:

| Exporter | Read | Write |
|----------|------|-------|
| verified EA16 build (1628) | yes | yes |
| EA15 (build 1500-1599) | yes | yes, with `WARNING: EA15 exporter (build N) is provisional ...`; check the import in EA |
| anything else | with a warning | only with `--allow-unverified` |

Any `xmi:version` other than 2.1 is refused.
