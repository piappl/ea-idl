# EA XMI 2.1

`eaidl` reads an XMI 2.1 file exported by Enterprise Architect as well as a `.qea`. Every read-only command works on
it (`run`, `diagram`, `packages`, `docs`, `export-model`, `export-diagrams`, `spellcheck`, `catalogue`,
`export-notes`), and `import-notes` can write edited notes back, so notes can be edited without the `.qea`. The other
write commands, `change` and `import-schema`, refuse an XMI source:

```
Error: change cannot write to an XMI file yet; import-notes is the only XMI write in this version
```

## Usage

Point `database_url` at the XMI file, as `xmi://PATH` or as a plain path ending in `.xmi`:

```yaml
database_url: xmi://model/core.xmi
root_packages: [core]
```

```bash
uv run eaidl run --config xmi.yaml > model.idl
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

Each command reads the XMI into a temporary `.qea` (GUIDs kept, integer ids reallocated), runs on it, and removes
it. A read-only command never changes the XMI.

## What reading XMI gives

On the test model (`tests/data/nafv4.qea`, exported as `core` and as the whole model) the IDL, package list, package
diagram, spelling report, notes, `export-model` and HTML docs are the same as from the `.qea`, except:

- **EA diagrams** are read (`t_diagram`, `t_diagramobjects`, `t_diagramlinks`): `docs`, `export-model` and
  `export-diagrams` show them, and an export holds only its own packages' diagrams. These differ from the `.qea`:
  - the order of a diagram's links. The `.qea` lists them in `Instance_ID` order, which the file does not carry, so a
    package page or diagram page lists the same relations in another order;
  - object `Sequence` values beyond their order: EA renumbers them 1..n on export;
  - `Instance_ID`s, and the objects EA invents a DUID for when a diagram is made through its API (the `.qea` has no
    `ObjectStyle` for them): matched by element, not by key;
  - the link EA leaves out of the export when its source object is not on the diagram (one link of the
    `measurement` diagram), and the link it writes for a generalization the `.qea` does not show on a diagram;
  - a link made through the API has `Geometry` NULL in the `.qea`; EA writes `SX=0;SY=0;EX=0;EY=0;`;
  - the sequence messages: EA writes a link for each, the `.qea` has none (the message is shown through its connector),
    so none is written to the temporary `.qea`. A package export leaves out the message connectors themselves;
  - a diagram's PDATA (`ShowRec`, `ShowRes`, `FormName`), which the file does not hold, and the hidden "diagram
    properties" record;
  - Swimlanes of a diagram made through the API: NULL in the `.qea`, EA's default in the file. For other diagrams the
    value is the `.qea`'s once the `SwimlaneFont=…;` that EA's export adds is cut (8 of 8 `core`, 11 of 11 `model`, 8 of 8
    probe and 8 of 13 probe5 diagrams in the test fixtures).

  A diagram object or link that shows an element or connector outside the export is dropped with a warning when the
  XMI is read through a temporary `.qea`. A link path is written `1:2$3:4$;` in the file and read as `1:2;3:4;`.
- **Order of tagged values.** Annotations that come from a class's tagged values (`@min`, `@ext::max_items`, ...)
  come out in tag-name order, ignoring case (names that differ only in case in exact-name order), the same from the
  `.qea` and from XMI: that is the order EA writes tags into XMI. This was a one-time change of the IDL generated
  from a `.qea`, which used to follow the order of the tag rows.
- **Order of classes.** Within a package, classes that don't depend on each other come out in EA's project-browser
  order (TreePos, then name), the same from the `.qea` and from XMI. EA renumbers `Object_ID` on every XMI import,
  so the old tie-break on it changed the IDL with each round trip. This was a one-time change of the class order
  generated from a `.qea`.
- **A tag with no value** (EA stores NULL, XMI writes an empty value) gives a bare annotation if the annotation takes
  no value (`@optional`, or a custom annotation without `idl_types`); an annotation that takes a value (`@min`,
  `@ext::max_items`, ...) is left out, since it is invalid IDL without one. Both log a warning naming the class and
  tag.
- **Relations leaving the export** are dropped with a warning, as for notes: a `core` export has no generalization
  or abstraction to a class outside `core`, and a Note's link to a connector outside it is removed.
- **Integer ids** (`Object_ID`, `Package_ID`, ...) differ from the `.qea`; use GUIDs to match things up. The
  package diagram's aliases (`pkg_3`) are such ids.

What EA's XMI does not hold at all, so it is missing or a default value in the temporary `.qea` (none of it changes
`eaidl`'s output on the test model):

- the diagram a connector belongs to (read for a sequence message only), connector end points and edges, whether a
  connector is bold, and whether a sequence message's source end is an aggregate;
- for packages, notes and parts: the abstract, active, root and leaf flags; for every element its effort, classifier
  and diagram id, and a class's PDATA4;
- a connector's `IsSpec`, `IsSignal` and `IsStimulus` flags;
- an operation's root and leaf flags (`IsRoot`/`IsLeaf`), and a parameter's default value;
- a package's last load and last save dates while they are the zero date of a package made through EA's API (EA
  exports a real date only);
- EA's own `LastImportFileDate` package tag.

An attribute with no type has the classifier `0` here, as in the `.qea` (the reader maps the file's missing
classifier to `0`).

What EA itself loses when it exports and re-imports a model, so it can't be read back either: the target role's display label, the sequence-message label
geometry, a connector's `target2`, `isRoot` and `isLeaf` where the `.qea` has `0`, and the hidden "diagram properties"
record of each diagram. EA's exporter also writes a default where the `.qea` holds nothing: an attribute's "const"
flag (`0`), an element's text position (`tpos`, `0`), a style for interaction fragments, `isModel=1` for the root
model package, and `Owned=0` in a connector end's style where the `.qea` style has no `Owned`.

Not yet verified against an EA export: columns `eaidl` or eacore reads that the test models have no value for (NULL
in the `.qea`, nothing in the XMI, or only one value), so the comparison with the `.qea` cannot tell whether they come
through. They are:

- a connector end's element (`SourceElement`/`DestElement`), and the source end's role note and qualifier
  (`SourceRoleNote`, `SourceQualifier`), which are read the same way as the target end's;
- an operation's stereotype, a parameter's notes, a parameter direction other than `in`, a requirement's stability,
  and an operation return type or parameter type that is a class (read as a reference to it, as for attributes).

A connector end's multiplicity (`SourceCard`/`DestCard`), the target end's role note and qualifier, a connector's
notes, an element's alias, an attribute's style, and an element's operations with their parameters, its constraints
and its internal requirements are read, checked against an EA 16 export that has them. A connector end's role type
(`SourceRoleType`/`DestRoleType`) is not in EA 16's export, so a model read from XMI has none. An operation's tagged
values and cross references (`t_operationtag`, and `t_xref` rows of an operation or parameter) are not read: the
test export has none, so their form in the file is unknown. A model that uses these needs an export with values
before reading it from XMI can be trusted for them.

Two internal requirements of one element with the same name and type (EA allows this) are read as one: the later
one is left out with a warning.

A value the reader does not recognise (an unknown date format, scope, flag or number) is left out with a warning
naming the record, column and value; the rest of the model is still read.

## Two flows

- **Patch the original export.** Export XMI from EA, export notes, edit, import into the same XMI, import the result
  into EA.
- **Apply to a fresh export.** The model moved on while the notes were being edited: export a new XMI and import the
  notes file into it. Notes match by GUID, so this works even though EA renumbers ids on every import. A note edited
  in the notes file that also changed in EA since the export is skipped as a checksum mismatch and keeps EA's value;
  a note not edited in the file is left alone; all other edits are applied. `--strict` refuses the whole import
  instead of skipping a mismatch.

## What is written

`import-notes` writes element, attribute and connector notes (package, class, attribute, connector and Note-object
notes as `export-notes` lists them). A connector note is the connector's `documentation/@value`; EA leaves the
attribute out for an empty note, and it is added when a note becomes non-empty. `eacore`'s XMI backend writes these notes, the properties and the structural edits listed below. Anything else
in the file is left byte-for-byte as EA wrote it: a write replaces only the changed values, at every copy EA keeps of
them, using EA's own escaping and encoding. Every write is re-read and checked before it replaces the output: the
file must read back with exactly the intended changes, and every reference between copies that the records do not
show (a profile application's owner, a `links` entry's ends, a diagram object's subject, a UML type, general,
supplier, client or annotated element) must still resolve unless it did not before, with the `thecustomprofile`
stereotypes in step with their profile applications; or nothing is written.

Relations leaving the exported package (e.g. a generalization to a class outside it) are ignored when reading.

### Properties the XMI backend can write

`eacore`'s XMI backend (`XmiBackend.apply`) also writes these columns, at every copy EA 16.1 rewrote when the same
edit was made in EA and the model exported again:

| Column | Copies written |
|--------|----------------|
| element name (class, package, Requirement: a UML `packagedElement`) | UML `packagedElement/@name`; EA's `element/@name`; `source`/`target` `model/@name` of every connector end on the element; for a package, `extendedProperties/@package_name` of every element in it (not the package's own: that names its parent). A package's object row and package row share these copies |
| element alias | `properties/@alias` |
| modified date | `project/@modified`; a package's `t_package` date is `times/@modified`. EA stamps the date on a rename or alias edit; the change set has to set it too |
| attribute name | UML `ownedAttribute/@name`; EA's `attribute/@name` |
| attribute alias | `style/@value` (inserted into an empty `<style/>`) |
| association name | UML `packagedElement/@name`; EA's `connector/@name`; `labels/@mt` |
| connector notes | `documentation/@value` |
| attribute multiplicity (`LowerBound`, `UpperBound`) | EA's `bounds/@lower` and `@upper` as written; UML `lowerValue/@value`, `upperValue/@value` and `upperValue/@xmi:type` (`*` is `-1` in a `uml:LiteralUnlimitedNatural`, a number a `uml:LiteralInteger`) |
| attribute type and classifier (`Type`, `Classifier`) | EA's `properties/@type`; UML `type/@xmi:idref`: `EAJava_<Type>` for a primitive (classifier `0`), the element's `EAID_…` for a class. The two must agree after the change: a class classifier needs the class's name as the type, classifier `0` a type with an `EAJava_<Type>` primitive in the file. EA moves `<type>` before `<lowerValue>` when an attribute changes between a primitive and a class; it is patched in place instead |
| association role (`SourceRole`, `DestRole`) | the UML end's `@name` (`ownedEnd`, or a navigable end's `ownedAttribute`); EA's `source`/`target` `role/@name`; `labels/@lt` / `@rt` with its visibility sign kept (`+owner`). `labels/@rt` is also read as the connector's top end label, which changes with it |
| association multiplicity (`SourceCard`, `DestCard`) | EA's `source`/`target` `type/@multiplicity` and `labels/@lb` / `@rb` as written; the UML end's `lowerValue/@value`, `upperValue/@value` and `upperValue/@xmi:type`, derived from `n`, `n..m` or `n..*` |
| tag value and notes (element, attribute and connector tags) | `tag/@value` (`value#NOTES#notes`, the other half kept) or an attribute tag's `@notes`; for element and connector tags, the profile application `<profile:NAME base_Class="…" NAME="…"/>` holding the effective value (Value, or Notes when Value is `<memo>`) |
| diagram name and notes | `properties/@name`; `properties/@documentation` (added when set) |
| diagram modified date | `project/@modified`, as an element's. `eaedit` stamps it on `update_diagram`; EA's API left it as it was |
| diagram object position and size (`RectLeft`, `RectTop`, `RectRight`, `RectBottom`) | the object's `geometry` (`Left=;Top=;Right=;Bottom=;`, Top and Bottom positive where the `.qea` stores them negative) |
| diagram object order (`Sequence`, a restack) | the order of the diagram's objects (Sequence ascending, ties by `Instance_ID` descending) and their `seqno`, numbered densely from 1: a Sequence reads back as the object's place |
| diagram link hidden (`Hidden`) | the link's `style` (`…Hidden=1;`) |

Refused, with nothing written:

- a tag with a value whose profile application is missing or ambiguous: EA would rewrite a copy that cannot be placed;
- emptying a name, alias or date: EA leaves an empty value out, so the attribute would have to be removed;
- renaming an element that is not a UML `packagedElement` (a Note, a Part), the export's root package or a connector
  other than an association, and a package's alias: not observed in EA yet;
- an edit where a copy EA rewrites is missing (e.g. a connector end without `model/@name`);
- an attribute bound that is not a whole number (or `*` for the upper bound), or a connector multiplicity that is not
  `n`, `n..m` or `n..*` (a bare `*` too): its UML bounds cannot be derived; a lower bound above the upper one;
- a classifier that is not a type element in this export (a class, data type, enumeration, interface, …);
- a multiplicity of a connector end whose UML end has no `lowerValue`/`upperValue`, or a multiplicity, type or
  classifier of an attribute without UML `lowerValue`/`upperValue`/`type` or EA's `bounds`/`properties`: EA would
  insert elements (an edit of a value, unlike an insert of the whole attribute, does not place them);
- an attribute type and classifier that would not agree (see above);
- the role or multiplicity of a connector other than an association, a first role on an end that has none (how EA
  labels it is not observed), and clearing a role.
- a diagram object's `ObjectStyle` that drops or changes its `DUID` (the object's key); a link `Style` or `Geometry`
  not ending in `;`, a `Style` holding `Hidden=` or a `Geometry` holding `Path=` (they share an attribute with
  `Hidden` and `Path`);
- any other diagram column: those the file does not hold (e.g. `HTMLPath`), Swimlanes (EA's export adds
  `SwimlaneFont=…;`), and a diagram's type, package, owner, position and created date, an object's or link's diagram
  and subject (not observed in EA).

Written, but not yet checked against EA's import of the result (EA was not observed making these edits):

- naming an association that has no name;
- the first notes of an element tag whose `tag` has no `@value` (written as `#NOTES#notes`);
- an attribute tag's value set where it was empty;
- a target end's role (`DestRole`), written as the source end's;
- a change of a multiplicity's upper bound (EA's edits changed lower bounds only), written to UML `upperValue` as an
  attribute's upper bound is.
- a diagram's author, version, StyleEx (`style2/@value`) and `style1` display flags (`ShowPrivate`,
  `Zoom`, `Orientation`, …: one key each), a diagram object's `ObjectStyle` (`style`), and a diagram link's
  `Geometry`, `Path` (a bend's `;` written `$`) and `Style`.

Not rewritten, as EA leaves them too: an attribute's `properties/@type` naming a renamed class, diagrams, `t_xref`,
and the profile application on a notes-only edit of a tag whose value is not `<memo>`.

### Structural edits the XMI backend can write

Adding, removing and moving whole things is written as text edits that insert, cut or move whole XML elements; the
rest of the file stays byte for byte. New things copy EA's own text for the same kind of object (ids, the profile
application, the `links` entries, the extension element), as EA 16.1 wrote it when the same edit was made in EA and
the model exported again. A new thing and its children in one commit (a class with its attributes, tags, stereotypes
and connectors) are built together.

| Kind | Insert / delete | Notes |
|------|-----------------|-------|
| tag | add, delete | a tag with a value on a class, package, Requirement, attribute or Association; a tag without a value on any element, attribute or connector (it has no profile application). An empty tag given a value, a value cleared, and a switch to or from `<memo>` as well: the profile application and the stereotype of the `thecustomprofile` profile are added or removed |
| stereotype on a class, package, attribute or Association | add, remove | from a profile embedded in the export, or the export's custom profile. On an association the label `«name»` is written too |
| attribute | add, delete, reorder | a new primitive type adds its `EAJava_<Type>` element |
| connector: Association, Generalization, Dependency, NoteLink | add, delete, reconnect an end | an association lives in its target's package |
| element: Class, Enumeration, Requirement, Package | create, delete, move | a Part is deleted with the element that owns it; deleting an element deletes the diagrams it owns |
| Note | create on a diagram, delete (alone or with its package) | UML `ownedComment` with an `annotatedElement` per NoteLink, EA's `uml:Note` element |
| package | create, delete (recursive: contents, tags, connectors and diagrams go too), move | a moved package's diagrams move into its new place in package-tree order |
| diagram (`t_diagram`) | create, delete | EA's `diagram` element, after the last diagram of its package's group in package-tree order; `localID` is the next Diagram_ID. A diagram of an element names it as `parent`. A type the export already holds, or Logical |
| diagram object (`t_diagramobjects`) | place, remove | objects in Sequence order (ties by `Instance_ID`, newest first) with `seqno` renumbered from 1; objects placed in one commit take `Instance_ID`s in the order they were placed (as on a `.qea`) |
| diagram link (`t_diagramlinks`) | show, remove | a new link after the diagram's other links; both ends must be on the diagram |

Refused, with nothing written, naming the record and the reason:

- a kind EA was not observed writing: an element of another type (Activity, ...), an operation, a constraint
  (`cannot insert ... into XMI: not observed in EA`); a Requirement created through eaedit, which leaves its PDATA1
  empty while EA mirrors the status there (the change is refused naming the column); a Note in a package created in
  the same change set, and a Note on a connector (`link_note` to a connector sets only the Note's PDATA4);
- a tag with a value on an Enumeration, a Note, a Part or a connector other than an Association (its profile
  application is not evidenced; a tag without a value has none and is written);
- a stereotype on a connector other than an Association (a Generalization, Dependency or NoteLink; the profile
  application of a Dependency is not evidenced either);
- a stereotype from an MDG profile the export does not embed (`profile P is not embedded in this export`); a
  stereotype on an Enumeration or a Requirement;
- a connector's navigable source end, aggregate ends, and connector types other than the four above;
- a new attribute's default written as an integer with a plus sign, a leading zero or as `-0` (`+3`, `007`): whether
  EA writes it as a `uml:LiteralInteger` or a `uml:LiteralString` is not observed;
- deleting an element that has operations, constraints or requirements;
- deleting an element or package without the diagrams it owns, and moving an element that owns diagrams (not
  observed in EA);
- deleting a Part without its owner;
- moving into a package with no name;
- a diagram of a type the export does not hold (other than Logical), of a package created in the same change set, or
  of a package moved in the same change set; a new diagram that would go where a moved package's diagrams go;
- a diagram object without a `DUID`, one showing a package, or one whose element is not in the export; removing an
  object while a kept link still has it as an end;
- a diagram link whose end is not on the diagram as the change set leaves it;
- deleting a diagram that a kept connector or element still names (a sequence diagram: its messages and
  interaction fragments name it);
- editing a sequence message (`show_message`, `set_message_order`): a package export does not hold the message
  connectors (`message … is not in this export`), and in a whole-model export it is not observed in EA;
- a diagram's PDATA with a key the file has no place for (`SuppCN`, `ShowRec`, `ShowRes`, `FormName`) set to other
  than the value every diagram in the test fixtures has.

Written with a warning, not into the file: stereotype definitions (`t_stereotypes` rows), and the "diagram properties"
`t_xref` row `eaedit`'s `create_diagram` adds. A package export holds neither; the stereotype applied to the element
is written. `preview` lists the warning (`xmi-not-written`) and `commit` warns of it too (a Python `UserWarning`, as
for a provisional exporter). A new diagram's PDATA is not read back: its keys go into `style1` (`HideRel` as
`HideRelationships`, `ShowSN` as `SequenceNotes`, `PSize` as `PaperSize`, …).

What the file cannot carry for diagrams, so it differs from a `.qea` and is never guessed: object `Sequence` values
beyond their order, `Instance_ID`s, the DUID EA invents anew on every export for an object made through its API, the
"diagram properties" `t_xref` row, and a package export's sequence-message connectors. Two diagrams created in one
commit are written in the order of their GUIDs (as `eaedit`'s change set lists them), not in the order they were
made.

Known difference from EA: deleting an element clears the references to it as `eaedit` does on a `.qea`: a Part's
property type and the suppliers in `t_xref`. EA keeps them.

Confirmed by EA 16.1's import (build 1628): EA's own edits of a test model were replayed through `eaedit` on EA's
export from before them. EA imported the result into a copy of that model, and its own export from after them into
another. `eacore diff` of the two showed only EA's usual import changes, new GUIDs of new tags, and the
differences between `eaedit`'s defaults and EA's API listed in `tests/eaedit/test_xmi_structural_parity.py`. That
covers:
- new things appended to their container, where EA sorts them on export;
- a package move that leaves its contents' extension entries in place;
- a navigable end with a multiplicity.

Confirmed by EA 16.1's import (build 1628) as well: EA's diagram edits of a second test model were replayed through
`eaedit` on EA's export from before them, and EA imported the result and its own export from after them into two
copies of that model. `eacore diff` of the two, with diagram objects compared by element, showed only EA's usual
import changes, the DUIDs EA invents for objects made through its API, new GUIDs of new rows, and the differences
between `eaedit`'s defaults and EA's API listed in `tests/eaedit/test_xmi_diagram_parity.py`. Every diagram object
had the same place, size and stacking, and every diagram link the same diagram and `Hidden`. That covers:

- new diagrams (one owned by an element), with their objects, a Note, its NoteLink and its diagram link; their
  `style1` written from `eaedit`'s PDATA;
- a diagram renamed and given notes and a new modified date (EA's import stores the written date); objects moved,
  resized, restacked and removed; objects placed in one commit stacked in the order they were placed; a link hidden
  and one shown; a diagram deleted;
- an element and a package deleted with the diagrams they own, a package moved with its diagram, a lone Note deleted;
- an attribute reorder; associations and dependencies that move with a moved end; a new attribute's non-integer
  default (`uml:LiteralString` for `1.5` and `abc`, `uml:LiteralInteger` for `-3`);
- `link_note` from an element to a Note (EA's API made the probe's NoteLink from the Note: a known difference);
- reconnecting a connector that a kept diagram shows (its diagram link stays).

A profile-less stereotype the model has no definition of (`brandNew5`): EA's API adds a `t_stereotypes` row, which the
export does not hold, and EA's import does not make one, from its own export or from ours. The element keeps the
stereotype by name.

Still not checked against EA's import: the edits of the diagram properties listed above as not checked against EA
(author, version, StyleEx, `style1` flags, `ObjectStyle`, a link's `Geometry`, `Path` and `Style`).

Not done: when EA reconnects an association it also rewrites the order of its ends (`memberEnd`/`ownedEnd` of the
target end first). The content is the same, and we rewrite the `type` only.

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

`--allow-unverified` lifts only the exporter gate, never a format refusal (see [Formats and export options](#formats-and-export-options)).

## Formats and export options

Export the package as **XMI 2.1** (EA's XMI type 11, "XMI 2.1" in the export dialog), with diagrams and none of the
extra options. It is the only XMI that EA 16.1 imports back without loss, so it is the only one eacore writes. The
other XMI 2.x types hold the same EA extension data and read the same model, but EA's own import of them loses data,
and an edit to them can be no better than that import.

### Which type gives which format

The type is the format chosen in EA's export dialog (`EnumXMIType` in EA's automation interface), as EA 16.1 writes
them:

| EA type | Format | Read | Write |
|---------|--------|------|-------|
| 11 | XMI 2.1, UML 2.1 | yes | yes (exporter gate above) |
| 19 | XMI 2.1, UML 2.1, without diagrams (type 11 with diagrams off; see the options) | with a warning | yes, with the warning |
| 10 | XMI 2.1, UML 2.0 | with a warning | refused |
| 12, 13, 14, 15 | XMI 2.1, UML 2.1.1, 2.1.2, 2.2, 2.3 | with a warning | refused |
| 16 | XMI 2.4 | with a warning | refused |
| 17, 18 | XMI 2.4.1 | with a warning | refused |
| 22, 25 | XMI 2.5, UML 2.5 and 2.5.1 | with a warning | refused |
| 0, 3, 8, 27-30 | XMI 1.1, UML 1.3 | refused | refused |
| 1, 6 | XMI 1.1 for Rose | refused | refused |
| 2, 5 | XMI 1.0 | refused | refused |
| 4, 7, 9 | XMI 1.2 | refused | refused |
| 20, 21, 24 | BPMN 2.0, XPDL 2.2, EA's native XML | refused | refused |
| 23, 26 | nothing (EA 16.1 writes no file) | | |

A refused file is named in the error, with the advice to export the package as XMI 2.1, e.g.
`... XMI 1.1 is not supported; export the package as XMI 2.1 (type 11)`. An XMI 2.x file whose UML namespace is not
one of those above (a newer EA) is refused naming the namespace, not read as 2.1.

### What is read

Types 10, 12-18, 22 and 25 read the same records as type 11, with one difference: an operation parameter's
direction `in` is not in the file, so it reads as no direction (EA's import of these types gives NULL too; eacore
does not map it back). They differ from type 11 only on the UML side (upper bounds as `LiteralUnlimitedNatural`,
`visibility` left out on associations, the UML 2.0 element names of type 10), which the reader does not take records
from. Types 22 and 25 also add a `umldi:Diagram` per diagram; the diagrams are read from EA's own diagram data, as for
type 11, and the `umldi` copy is ignored.

### Why the other types are refused for writes

Each is read with this warning, and a write (`import-notes`, `eaedit apply`, an MCP commit) is refused:

```
WARNING: XMI 2.4.1 with UML 2.4.1: EA's import of this format loses data (parameter directions, note links, constraints); edits are refused. Export the package as XMI 2.1 (type 11).
```

What EA 16.1's import of each loses, against a type 11 import of the same package:

- XMI 2.1 with another UML version, 2.4, 2.4.1, 2.5 (observed for types 10, 12, 17 and 22, and expected for the
  others, which carry the same EA extension content): every note linked to a package gets a second note link; an
  element constraint becomes an extra Constraint element with a note link; a parameter's direction `in` is lost; the
  CustomProperties of association-end attributes gain `isUnique`.
- XMI 1.1: on most connectors the destination becomes non-navigable and `IsLeaf`/`IsRoot` are lost; attributes lose
  their classifier `0`; some connector end properties and directions are lost. It is also not read.
- XMI 1.0, 1.2, Rose, BPMN, XPDL and EA's native XML are not EA's XMI round trip; they are not read.

### Export options

The options of EA's XMI export dialog (and of `ExportPackageXMIEx`), each on type 11:

| Option | In the file | Read | Write | Warning |
|--------|-------------|------|-------|---------|
| Export diagrams off (type 19) | no diagrams | yes, with no diagrams | yes | `WARNING: this export has no diagrams; if it was exported without them, EA's import deletes the package's diagrams.` |
| Stubs of child packages (flag 1) | sub-packages as stubs | yes, the stubs only | refused | `WARNING: this export holds stubs of its sub-packages; importing it deletes their contents; edits are refused.` |
| No EA extensions (flag 2) | only EA's diagram data | yes, without tags, stereotypes and most element data | refused | `WARNING: this export was made without EA's extensions: tagged values, stereotypes and most element data are missing; edits are refused.` |
| Diagram images: PNG | an `Images/` folder, `imgL;imgT;imgR;imgB` in each diagram object's geometry, and objects at their drawn size | yes, at the drawn sizes | yes | none |
| Format XML output off | the model on one line after the declaration | yes | yes, still on one line | none |
| Use DTD | nothing changes in XMI 2.1 | yes | yes | none |

An import replaces the package, so what an export leaves out is deleted by importing it: a no-diagrams export
deletes the package's diagrams, a stubs export the contents of its sub-packages, a no-extensions export the tags,
package stereotypes, dates and more. A no-diagrams export can still be edited (with its warning); stubs and
no-extensions exports cannot. On a PNG export a moved or resized diagram object gets its new `Left/Top/Right/Bottom`
and keeps its `imgL...` values as they were; the images themselves are not redrawn. A PNG export also writes each
diagram object at the size EA draws it, not the size stored in the model (5 objects differed in EA 16.1's test
export, e.g. a class's Bottom 146 where the model holds 120), so reading one gives the drawn sizes and importing one
presumably stores them (not tested); exporting does not change the model itself. The other flags of
`ExportPackageXMIEx` (4 to 512) change nothing in the file.

eacore detects the options as EA 16's exports show them, an assumption not yet checked on a version-controlled
package: `stubs` when any `flags` in EA's root `xmi:Extension` has `savedasstub="TRUE"`, `no-extensions` when that
extension has no `elements` (or is missing), `no-diagrams` when it has no `diagrams`.
