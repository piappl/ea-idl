# eaedit

Scoped editing of Enterprise Architect `.qea`/`.qeax` repositories outside EA, built on [eacore](./EACORE.md).
Every edit is a named operation that writes the rows EA itself would write. Stereotypes come from
catalogues (MDG technologies, YAML, or what the model already uses), so a new element gets its stereotype
and its tagged values, and a new connector is checked against the profile's rules.

## Quick start

```python
from eaedit import Session

# The focus package must already exist when the session opens, so focus the root and create Demo inside it.
s = Session.open("model.qea", focus=["Model"], policy="connected", catalogues=["docs/examples/eaedit-catalogue.yaml"])
s.create_package(parent="Model", name="Demo")
s.create_element(package="Model::Demo", name="Engine", stereotype="Example::Block")
s.create_element(package="Model::Demo", name="Controller", stereotype="Example::Block")
s.set_tag(target="Model::Demo::Engine", name="owner", value="Propulsion team")
s.connect(source="Model::Demo::Controller", target="Model::Demo::Engine", type="Association")
print(s.preview().report)   # what would change, new integrity issues, warnings
s.commit()                  # one transaction; nothing is written before this
```

Operations return an `OpResult` (`guid`, `warnings`). `s.undo()` reverts the last operation. `s.revert(i)` takes
back logged operation `i` (0-based, any operation, whoever ran it) as if it had never run: the operations after it
are taken back and replayed with their logged times, GUIDs, arguments, actors and authors, under the session's
focus and policy. Rows record their author: an operation replayed as someone other than the session's author (a
change package applied with its own author) is logged with that author, which every later replay (a revert, a
resume) keeps. When a later operation no longer applies (it renames the element the reverted one created, say), the
revert is refused with a `DependsOnError` (an `InvalidOperationError`) reading `change <n> (<op>) depends on it:
<reason>`, where the message counts from 1 and `depends_on` holds the same change's 0-based log index; the session
keeps its working copy, log and warnings (its `version` still moves on). The log shrinks by one: a revert is not
logged as an operation of its own.

Every logged operation has a `serial` (`LoggedOp.serial`), a number its session never gives another operation: not
after an undo or a revert (the operations replayed by a revert keep theirs), and not across a resume (the change file
stores each operation's serial and the session's `next_serial`). It names a change for good where a log index does
not: the browser's revert names the change by it.

```bash
uv run eaedit preview model.qea changes.yaml -c profile.xml --focus Model::Demo   # model is not written
uv run eaedit apply   model.qea changes.yaml -c profile.xml --focus Model::Demo   # replay and commit
uv run eaedit catalogue build profile.xml model.qea -o catalogue.yaml
uv run eaedit catalogue show catalogue.yaml [Example::Block]
```

`-c/--catalogue` and `--focus` can be repeated. A `--focus` package must already exist when the session opens. `--policy` (default `connected`) and `--author` are described below.

## Sessions, focus and policies

A session works on an in-memory copy of the repository. The file changes only on `commit()`.
The focus is a list of packages (qualified name or GUID); it includes their sub-packages. The policy says what
happens when an operation touches something outside the focus. With no focus nothing is restricted.

| Policy | Outside the focus |
|--------|-------------------|
| `package` | Refused (`ScopeError`). A connector counts as inside only if both ends are. |
| `connected` (default) | Refused, except a connector with at least one end inside the focus. |
| `advisory` | Allowed, with a `scope` warning for everything `package` would refuse, including crossing connectors. |
| `off` | Allowed silently. |

Deleting an element or package cascades like EA does, including the element's details (requirements, scenarios,
files, constraints, ...) and those of its attributes, operations and connectors. Rows that point at a deleted row are reset to EA's "unset"
value and reported as `reference-cleared`. Clearing a reference in a row outside the focus counts as touching
that package, so under `package` and `connected` it raises `ScopeError`.

A focus root itself belongs to its parent package's contents: under `package` and `connected`, renaming, moving,
deleting or otherwise changing the focus package's own rows raises `ScopeError` (`advisory` warns). Focus its
parent to change it. Its sub-packages and contents are inside the focus as usual.

A refused operation is rolled back completely. `commit()` re-checks scope over the whole change.

**Timestamps.** EA stores CreatedDate and ModifiedDate as local time with no zone, in the timezone of the Windows
machine running EA. eaedit writes the local time of the machine it runs on, so in a container on UTC its dates
would be hours off from EA's. Pass `Session.open(..., timezone="Europe/Warsaw")`, or set `TZ=Europe/Warsaw` in the
environment, to write the same local time as EA. Replaying a change file reuses the timestamps recorded in the file
and ignores the clock.

## Identifiers

Anywhere an operation takes an element, package, attribute or connector, give either:

- a GUID, with braces: `{1A2B...}`;
- a qualified name: `Model::core::Message` (element), `Model::core::Message.size` (attribute).

Connectors have no reliable name, so address them by GUID (`find_connectors` lists them). An ambiguous name
raises `AmbiguousNameError` listing the candidate GUIDs.

## Operations

| Area | Operations |
|------|------------|
| Packages | `create_package`, `update_package`, `move_package`, `delete_package(recursive=)` |
| Elements | `create_element`, `update_element`, `move_element`, `delete_element` |
| Stereotypes, tags | `add_stereotype`, `remove_stereotype`, `replace_stereotype`, `set_tag`, `delete_tag` |
| Attributes | `add_attribute`, `update_attribute`, `move_attribute`, `delete_attribute`, `set_classifier`, `link_attribute`, `unlink_attribute`, `add_attribute_for` |
| Connectors | `connect`, `update_connector`, `reconnect`, `delete_connector` |
| Several as one | `batch` |
| Queries (not logged) | `get`, `list`, `tree`, `search`, `find_connectors` |

Notes:

- New elements and packages get EA-like defaults; the Package `t_object` row is created with its `t_package`.
  `TPos` is left NULL, as EA does.
- `create_element` takes the base type from the stereotype's catalogue entry; pass `type=` if it applies to several.
- `replace_stereotype(target, old, new)` removes `old` and adds `new` as one operation: one log entry, one undo,
  and if either half fails neither is kept (e.g. switching an element's IDL kind from `IDL::idlStruct` to
  `IDL::idlUnion`).
- `create_and_place(diagram, package, name=None, type=None, stereotypes=(), rect=None, at=None, label=None)` creates
  an element in `package` and places it on `diagram` as one operation (one log entry, one undo; if either half fails
  neither is kept). The first stereotype is applied as `create_element` takes it (so it can decide the type), the
  rest as `add_stereotype`; `rect=None` puts it in `place`'s free spot, `at=[left, top]` instead of `rect` takes the
  default size for the kind. Without `name`, eaedit names it `New<label><n>` (`label`, else `type`, letters and
  digits only; `n` the first number no element of the package uses: only the package's elements count, not its
  diagrams or sub-packages). The chosen name is logged as the `name` argument, and the free spot (no `rect`, no `at`)
  as the `rect` argument, so replay gives the same name and place on any base (`place` and `add_note` log their free
  spot the same way). Returns the element's GUID.
- `add_attribute_for(conn, name=None)` creates the attribute an Association stands for, on its source: named `name`,
  else the target role, else the target's name in lowerCamel; typed by the target; bounded by the target
  multiplicity. The target role is set to the name, so the attribute and the association are linked; a target role
  of another name is renamed so, with a `role-renamed` warning. One log entry, one undo; refused for a
  non-Association, when the link already exists, or when the name is taken.
- `batch(ops)` runs several operations as one: `ops` is a list of `{op: <name>, args: {...}}` (as a change file
  logs an operation), run in order, each as it runs on its own (its GUIDs minted in order, so a replay mints the
  same; its follow-ons and warnings). It is one log entry, one undo and one revert; if any operation fails, none of
  them stays. What an inner operation decides itself (a default name, a free spot) is logged in its own `args`.
  Unknown operations, arguments that do not fit an operation, and a `batch` inside a batch are refused before
  anything runs. Returns what each operation returned, in order (`OpResult.guid` is that list).
- `update_*` take column-style fields (`s.update_element(el=..., alias="x")`).
  `update_element` takes `name`, `alias`, `notes`, `status`, `version`, `phase`, `scope`, `complexity`,
  `abstract`, `author`, `keywords`, `multiplicity`, `leaf`, `root`, `active`, `gentype` and `genlinks` (EA's
  `Parent=X;` / `Implements=X;` text: the aliased type of an IDL typedef, a type the model does not hold).
- Renaming an element (`update_element(name=)`) also sets the type text of every attribute typed by it (its
  classifier) to the new name, as EA shows them, inside the same operation (warning `type-followed` with the
  count). Attributes typed by name only (no classifier) are left as they are. Like the link follow-ons below, it
  runs only in a session with follow-ons (`follow_ons`), so an old change file replays as recorded.
- Session methods also take positional arguments in the operation's parameter order (`s.delete_element("X")`,
  `s.create_element("Model::Demo", "Engine")`); the log records them by name.
- `move_element` moves nested elements with their owner. Moving a nested element on its own unnests it (ParentID
  reset, `unnested` warning), since its owner stays in the old package. Diagrams owned by moved elements move too.
- Adding a stereotype also adds the tags it defines (own and inherited) that the target lacks, with catalogue defaults.
  A profile-less stereotype the model has never used is registered in `t_stereotypes` and referred to by GUID, as
  EA does; this repository-wide row never counts against the focus. A stereotyped connector gets the label EA
  shows on it (`«S»`; `«abstraction»` above it on an Abstraction).
  Removing a stereotype keeps its tags (`stereotype-removed-tags-kept`).
- Attribute links. An attribute is linked when an Association runs from its owner to the element its type names
  (classifier first, else the name in the same package, else the one element of that name in the model) and its
  target role is the attribute's name. `link_attribute(attr)` creates that Association (direction
  `Source -> Destination`, target role = attribute name, no target cardinality: EA leaves the DestCard of such links
  NULL) and returns the connector GUID. It refuses when the attribute is already linked or its type is primitive,
  not a model element, or ambiguous (the message says which). `unlink_attribute(attr)` deletes the Association and
  keeps the attribute; it refuses when the attribute is not linked. Neither, nor `connect`, ever creates an attribute.
- Linked attributes keep their Association in step, inside the same logged operation (one undo step) and reported as
  warnings, `link-followed` for a change and `link-deleted` for a deletion: `update_attribute(name=)` renames the
  target role; `update_attribute(type=)` retargets the Association to the new type element (same rule as above), or
  deletes it when the new type is primitive, not a model element or ambiguous; `update_attribute(lower=/upper=)` rewrites the target cardinality only when the Association
  already has one (EA form: `1`, `0..1`, `0..*`, `1..5`), a NULL cardinality stays NULL. `delete_attribute(attr,
  keep_association=False)` deletes the Association with the attribute unless `keep_association=True`. Unlinked
  attributes touch no connector. The follow-on edits a connector that the type's package also owns, so under policy
  `package` it can be refused with a `ScopeError` naming the connector; policy `connected` allows it.
- These follow-on rules change what existing calls do for every client, not only the browser: an agent or a script
  that renamed, retyped or deleted a linked attribute used to leave its Association behind and now gets it moved or
  deleted too. The follow-on happens inside the same logged operation, so the log gains no operations. Change files
  are versioned for this: `changefile.save` writes `follow_ons: 1` in the header of every new file, and a file
  without that key (recorded before the rule, possibly with a manual `delete_connector`, `update_connector` or
  `reconnect` after the attribute operation) replays without follow-ons, exactly as recorded: `delete_attribute`
  then leaves the Association as with `keep_association=True`, and `update_attribute` touches no connector. The
  session that replays such a file stays without follow-ons and saves without the flag, so its own later
  operations stay consistent with the file. Replaying an unflagged file into a session that already has operations
  is refused, since one file cannot hold both behaviours. `keep_association=True` is the opt-out for
  `delete_attribute` only; renaming, retyping and changing the multiplicity have none.
- `connect` with a stereotype checks both ends against the profile's connector rules and warns, never refuses.
- Text views (`eaedit.text`: render, parse, `plan`) plan an edited package or diagram text as these operations.
  One deliberate difference from EA: a stereotype the plan applies (a new class's kind and implied stereotypes, an
  added stereotype) brings its tags with catalogue defaults, as above; the plan then unsets every such tag the text
  does not write, because the text names every tag that has a value. The plan item says so ("(N stereotype tags
  left unset)").

## Catalogues

A catalogue lists stereotypes: base types they apply to, tags (type, values, default), inheritance and
connector end constraints. Sources, most authoritative first:

1. **YAML** (including the IDL catalogue written by the `eaidl catalogue` command);
2. **MDG technology XML**;
3. **inferred** from a `.qea` (also from the model being edited, unless `infer=False`).

For each stereotype the highest-precedence source wins; within a level, the order given. Bare names resolve if
unambiguous, otherwise write `Profile::Name`.

A stereotype inherits the tags of every parent its MDG lists (`generalizes` and `baseStereotypes`), including
parents from other profiles. NAFv4-Core builds on EA's own BPMN 2.0 and SysML 1.4 profiles, so to add the same
tags as EA, also load EA's `BPMN 2.0 Technology.xml` (in EA's `MDGTechnologies` folder) and
`docs/examples/sysml14-catalogue.yaml` (EA has no SysML file to read). A parent no catalogue defines gives a
`missing-base` warning.

When a stereotype is applied, each new tag gets its Notes as EA writes them: `Values: a,b` for an enumeration or
boolean, then `Default: x` when the tag has a default.

Stereotypes a model uses without a profile (no `FQName` in EA's stereotype list) are inferred under the profile
`(unknown)`. A bare name found both there and in a named profile means the named one. Applying an `(unknown)`
stereotype writes it as EA does: by name, plus `GUID=` of its `t_stereotypes` row when one applies to the target's
base type. The `(unknown)` profile name is never written to the model.

```yaml
profile: Example
source: {kind: yaml, file: profile.yaml}
stereotypes:
  - name: Block
    applies_to: [Class]
    abstract: false
    generalizes: []
    tags:
      - {name: kind, type: enumeration, values: [hardware, software], default: software}
    constraints:                    # connector stereotypes: allowed ends
      - {role: client, target: Example::Block}
```

A file may hold one catalogue (a mapping) or several (a list). `eaedit catalogue build` merges any mix of sources
into one YAML file (one catalogue per profile); `eaedit catalogue show` lists a catalogue or prints one stereotype
with its inherited tags. A different command, `eaidl catalogue -o idl.yaml` (the eaidl CLI, not eaedit), writes the stereotypes eaidl itself reads.

**MDG errata.** Vendor MDG files sometimes contain mistakes that break their own rules. The parser applies a small
table of known textual fixes before parsing and records them in the catalogue's `source.errata`. Example: the
NAFv4 files spell the realization role `realizingMeassage`, which would reject a valid ResourceExchange to
ResourceMessage realization.

## Diagrams

Diagram operations write only diagram rows (`t_diagram`, `t_diagramobjects`, `t_diagramlinks`, a diagram's own
`diagram properties` row), notes and their note links, and on sequence messages `DiagramID`, `SeqNo` and `PDATA5`.
They never change model content. A diagram belongs to its owning package (or element), so scope rules apply to it.
Mint-once identifiers (GUIDs, and the DUID of each diagram object) come from the session, so change files replay
byte for byte.

| Area | Operations |
|------|------------|
| Diagrams | `create_diagram(owner, name, type)`, `update_diagram`, `delete_diagram` |
| Objects | `place(diagram, element, rect=None, at=None)`, `set_bounds`, `set_stacking`, `remove_from_diagram` |
| Connectors | `show_connector`, `hide_connector` |
| Creating on a diagram | `create_and_place(diagram, package, name=None, type=None, stereotypes=(), rect=None, at=None, label=None)` |
| Notes | `add_note(diagram, text, rect=None, at=None)`, `set_note_text`, `link_note(note, target)` |
| Sequence messages | `show_message(diagram, connector, order=None, offset=None)`, `set_message_order(diagram, connectors)` |
| Layout | `layout(diagram, spec)`; `plan_layout(session, diagram, spec)` computes the same positions without staging |

- `type` is a UML type (`Class`, `Sequence`, ...) or an MDG view by name. The P2, P6, L7 and P7 views, and plain
  `Sequence` and `Custom` (written with the defaults read from the hand-made p6 row and from the hand-made Custom rows
  P2, L7 and P7), do not warn. Every other UML type (`Class`, `Activity`, `Package`, ...) and every other view warns
  `unverified-default`.
- `update_diagram(diagram, **fields)` takes `name`, `notes`, `page_width` (`cx`), `page_height` (`cy`) and
  `orientation` (`P` portrait or `L` landscape).
- A diagram is found by `package::name`, also when an element owns it, so `create_diagram` and `update_diagram(name=)`
  refuse a name another diagram of the same package has (the error names that diagram's GUID).
- `place`, `set_bounds`, `set_stacking` and `remove_from_diagram` return the diagram object's DUID (`""` for an object
  without one); the other operations return the GUID of the diagram, note or connector they act on.
- Elements go on a diagram wherever you place them; `place` without `rect` finds a free spot. A Part is kept inside its
  owner's rectangle (`moved-inside-owner`). When both ends of a connector are on the diagram its link row is written,
  as the GUI does. A note on a connector is stored as EA does (the note refers to the connector in `PDATA4`, `NType`
  1); `NType` 1 comes from the single hand-made sample, so it warns `unverified-default`. A note on an element gets a
  `NoteLink` from the element to the note. Linking it again returns the existing link (`already-linked`) and writes
  its missing link rows on diagrams showing both ends.
- A sequence message is shown on one diagram: `show_message` refuses a message another diagram shows (the error names
  it). An explicit `order` already taken on the diagram moves that message and the later ones down one, and a
  message shown again leaves its old place first, so the diagram's numbers stay unique. Shown again without an
  `order`, a message keeps its number. `set_message_order` numbers the messages it is given 1..k and the diagram's
  other messages after them, in their stored order. An SVG import shows new messages first, then applies the file's
  order with one `set_message_order` when it ranks the messages differently from the stored numbers (so a file
  numbered with gaps is applied once).
- Deleting an element or connector removes its diagram rows. A note shown nowhere else is deleted with its last
  object: by `delete_element`, by `remove_from_diagram` and by `delete_diagram` (and by an SVG import that drops it).
- A dangling diagram object (its element is gone) is carried through untouched by every operation, layout and
  import.

**`Rect`** is `(left, top, right, bottom)` in SVG orientation: `y` grows downwards, all values are non-negative,
`left < right`, `top < bottom`. The database stores `RectTop`/`RectBottom` negated; eaedit converts. Any 4-sequence is
accepted (a change file stores a list).

### Layout specs

`layout` takes a dict with a `pattern`, naming elements by qualified name or GUID, and optionally `page`
(`[width, height]`, default the diagram's `cx`/`cy`). Elements already on the diagram keep their size; others get one
that fits their name and attributes. Objects the layout is not given stay put and the layout goes below them. The same
spec always gives the same positions.

| Pattern | Keys |
|---------|------|
| `layers` | `rows` (list of lists of elements), `direction` (`down` or `right`), `gap` |
| `hub` | `center`, and `above`, `below`, `left`, `right` (lists of elements), `gap` |
| `contain` | `owner`, `children` (default its Parts), `padding` |
| `suggest` | `elements` (default everything on the diagram), `focus` (centred in its layer), `gap`; layers follow connector direction, notes go right of their element |

When the content does not fit the page, `layout` warns `page-overflow`, with a suggested split into several
diagrams. Elements shown twice on a diagram are skipped (`layout-skipped`).

### Preview

`session.preview()` has `diagrams`: for each diagram the session created or changed, a `RenderedDiagram` (`guid`,
`name`, `svg`, `png`) of how it will look after commit. `png` is always None there: `Session.preview` never asks for
one. It is rendered from a temporary copy of the model with the staged changes applied; the model is not touched.
Pass `render=False` to skip it. The same renderer is available directly as
`eaedit.diagrams.render.render_working(session, diagrams=None, png=False)`; `png=True` fills `png` when `cairosvg` is
installed.

```bash
uv run eaedit preview model.qea changes.yaml --out previews/      # also writes previews/<diagram name>.svg
uv run eaedit diagram export model.qea Model::pkg::Overview -o overview.svg
uv run eaedit diagram import model.qea overview.svg [--owner Model::pkg] [--apply]   # previews unless --apply
```

`diagram import` takes `--focus`, `--policy`, `-c` and `--author` like `preview`. Both render diagrams only with
`--out`.

### eaedit SVG

An exported SVG is an ordinary picture with `data-ea-*` attributes added. Import reads only those attributes;
colours, text, fonts and everything else are presentation and ignored. Export, then import with no edit, stages
nothing. An agent can edit the exported file, or write one from scratch with these attributes.

On the `<svg>` element: `data-ea-diagram` (the diagram's GUID; leave it out to create a new diagram), `data-ea-name`,
`data-ea-type` (a new diagram needs both, and `import --owner PACKAGE`). Changing the name renames the diagram;
changing the type of an existing diagram is not done (warning `type-kept`).

On any element (`<g>`) for an object on the diagram:

| Attribute | Meaning |
|-----------|---------|
| `data-ea-guid` | GUID of the element or note. Required, except on a new note and a dangling object. |
| `data-ea-duid` | The diagram object's DUID: tells apart an element shown twice. Optional. |
| `data-ea-rect` | `left,top,right,bottom` (see `Rect`). Required. |
| `data-ea-z` | Stacking order (`Sequence`), an integer of at least 1; applied with `set_stacking`. Optional; left out for an object with no `Sequence` (0 or unset), and 0 is accepted for such an object. |
| `data-ea-kind` | `element`, `note` or `readonly`. |
| `data-ea-text` | A note's text. |
| `data-ea-id` | Only on a new note (no GUID): any label unique in the file, so note links can name it. |

On a connector, note link or message:

| Attribute | Meaning |
|-----------|---------|
| `data-ea-guid` | GUID of the connector (required, except on a new note link). |
| `data-ea-kind` | `notelink` or `message`; none for an ordinary connector. |
| `data-ea-hidden` | `1` to hide the connector's link on this diagram, `0` to show it. |
| `data-ea-from`, `data-ea-to` | A note link's two ends (element, note or connector GUIDs, or a new note's `data-ea-id`). Required on a new note link. |
| `data-ea-seq`, `data-ea-offset` | A message's order and vertical offset. |

Rules:

- Import applies the difference between the file and the diagram: an element with a group and no object is placed, one
  whose rectangle differs is moved, an object whose group is missing is removed from the diagram. A connector whose
  group is missing is left unchanged; use `data-ea-hidden="1"` to hide it.
- Removing a note's group deletes the note if it is on no other diagram.
- A file that breaks a rule is refused with a message naming the group, and nothing is staged: not XML or root not
  `<svg>`; an object without `data-ea-rect` or `data-ea-guid` (a group with a `data-ea-guid` of an element but no
  `data-ea-kind` and no rect counts as one); an unknown GUID or `data-ea-kind`; a bad rectangle, a
  `data-ea-z` changed to below 1, a `data-ea-hidden` other than 0 or 1; `data-ea-id` or `data-ea-duid` used twice; a connector whose ends
  are not both shown; a note link whose ends are not both shown or that has no note at an end; a Part outside its
  owner's rectangle when the file changed the Part's or the owner's rectangle (a Part already outside, e.g. placed
  before its owner or left behind by `set_bounds` on the owner, is carried as it is).
- `data-ea-kind="readonly"` marks objects eaedit has no operation for (interaction fragments, boundaries, text), and
  dangling objects, whose element is gone: those have no `data-ea-guid` and are named by `data-ea-duid`. They are
  kept where they are; moving or dropping one only warns `readonly-kept`.
- A new note's `data-ea-z` is applied like any other object's, so a file written from scratch, imported, then
  imported again naming what it created stages nothing.
- A Part is checked against its owner's new rectangle, so when you move an owner, move its Parts in the same file.

### Limitations

| Limitation | How it will be lifted |
|---|---|
| Views other than P2, P6, L7 and P7, and UML diagram types other than `Sequence` and `Custom` (such as `Class`), work but warn `unverified-default`. | Hand-made samples of each view turn their defaults into verified ones. |
| eaedit cannot create bend points or set a connector's route style or label positions. Existing routes, bend points and label positions are kept. | Operations (and SVG rules) for waypoints, route style, label offsets. |
| Objects eaedit has no operation for (interaction fragments, boundaries, swimlanes, hyperlinks, text, images, ...) are carried through unchanged; the SVG marks them `readonly`. | One operation set (and SVG rule) per object kind, as needed. |
| Per-object appearance (colours, fonts, line widths), feature visibility and diagram-wide settings (`StyleEx`, `PDATA` switches) are written with EA's defaults and otherwise preserved, not editable. | Appearance and visibility operations mapping to those style keys. |
| Matrix, Kanban and other special diagram modes are not supported. | Only if needed. |
| Changing an existing diagram's type (EA's "Change Type") is not supported; import warns `type-kept`. | An `update_diagram` type change mapping to EA's rows. |

See [docs/examples/eaedit-diagram.yaml](./docs/examples/eaedit-diagram.yaml), a change file on `tests/data/empty.qea`
that creates two classes, a Class diagram, a layout and a note.

## Warnings

Operations succeed with warnings when the catalogue or defaults are doubtful; errors are for things that cannot
be done. Warnings appear in `OpResult.warnings`, `session.warnings` (until `commit()`) and the CLI output.

| Code | Meaning |
|------|---------|
| `unknown-stereotype` | Not in any catalogue; the name is stored as given. |
| `ambiguous-stereotype` | Bare name matches several profiles; stored without a profile. |
| `abstract-stereotype` | The stereotype is abstract. |
| `missing-base` | The stereotype inherits from one no loaded catalogue defines (often one of EA's built-in profiles); EA would add its tags, eaedit cannot. |
| `wrong-base-type` | The stereotype does not apply to the target's base type. |
| `unknown-tag` | `set_tag` named a tag none of the target's stereotypes defines. |
| `stereotype-removed-tags-kept` | A stereotype was removed; its tag rows stay. |
| `connector-end` | An end does not satisfy the stereotype's connector constraint. |
| `diagram-link-dropped` | `reconnect` dropped a diagram link: the new end is not on that diagram or has no diagram object identifier. |
| `unnested` | `move_element` moved a nested element away from its owner; it is no longer nested. |
| `reference-cleared` | A delete reset a reference in a surviving row. |
| `unverified-kind` | The type's storage was not checked against EA-made data. |
| `unverified-default` | Defaults for a new row are a best guess, not checked against EA-made data. |
| `moved-inside-owner` | A Part's rectangle was moved inside its owner's. |
| `already-on-diagram` | `place` named an element the diagram already shows. |
| `already-linked` | `link_note` named a target the note is already linked to; the existing link is returned. |
| `page-overflow` | A layout does not fit the page; the message suggests a split. |
| `layout-skipped` | An element shown twice on the diagram was not moved by a layout. |
| `readonly-kept` | Import left a read-only diagram object as it is. |
| `type-kept` | Import did not change an existing diagram's type. |
| `scope` | Outside the focus under `advisory`. |

## Change files

`save(session, path)` writes the session's operation log; `replay(session, path, author=None)` re-runs it:

```python
from eaedit.changefile import save, replay
save(s, "changes.yaml")
replay(Session.open("other.qea"), "changes.yaml")
```

The file is YAML (`eaedit: 1`, `author`, `next_serial`, then `ops` with `op`, `serial`, `at`, `args`, `created`,
and `actor` when the operation was run by a named client such as the browser UI, `ui`; replay carries it over; and
`author` when the operation ran as someone other than the session's author, which replay then prefers). An operation
without a `serial` (a file written before serials) gets the next one after those before it when the file is read. A
replay numbers the operations as new ones of the session it replays into; `replay(..., keep_serials=True)` (a
resume of the session's own log) keeps them and moves the session's counter past the file's `next_serial`. Each operation stores the
timestamp it ran at and the GUIDs it created, so replaying onto the same starting model gives identical rows.
Arguments are logged as plain values (tuples and sets as lists, paths as text, enums by value); an operation called
with anything else is refused before it runs. Replay
records each operation's own author, else the change file's, unless you pass `author=` with `author_wins=True`: the
command line's `--author` does that, so an explicit `--author` is what every row records, per-operation authors
included (without `author_wins`, `author=` only stands in for the change file's). A replay failure names the
operation number. See
[docs/examples/eaedit-example.yaml](./docs/examples/eaedit-example.yaml).

## Safety

- `commit()` writes only changed rows, in one transaction, and refuses if the file changed since it was opened
  or another program (EA) holds it. Close the model in EA first.
- It also refuses (`CommitRefusedError`, CLI exit 1) when the edit introduces new integrity errors (checked with
  `eacore check`). Problems already in the model are ignored.
- Under `package`/`connected`, a scope violation at commit also refuses.
- Work on a copy while trying things out; `eaedit preview` never writes.
- An XMI export is written in place, and only if every change can be placed exactly (see [XMI exports](#xmi-exports)).

## XMI exports

`Session.open` (and every `eaedit` command) also opens an EA XMI 2.1 export. The content decides, not the
extension: a file with `<xmi:XMI` in its first 4 KiB is read as XMI (`eacore.backends.open_backend`), anything else
as a repository. Queries and previews work as on a `.qea`; `commit()` writes the changes into the same file, in
place, through `eacore`'s XMI backend. It replaces only the changed values and re-reads the result before it
replaces the file, so a write that would not read back exactly as intended leaves the file untouched.

Property and structural edits can be written (see [XMI.md](./XMI.md#what-is-written)): names and aliases of elements,
packages and attributes; element, attribute and connector notes and Note text; attribute types, classifiers and
multiplicities; connector roles and multiplicities; values and notes of existing tagged values; and the modified
dates the operations stamp. In operation terms: `update_element` (name, alias, notes), `update_package` (name, notes),
`update_attribute` (name, alias, notes, type, lower, upper), `set_classifier` on an attribute, `set_tag` on an
tag, `update_connector` (name, notes, roles, cards) and `set_note_text`. Structural operations are written too:
`create_element`, `create_package`, `add_attribute`, `connect`, `set_tag` and `delete_tag`, `add_stereotype`,
`remove_stereotype` and `replace_stereotype`, `move_element`, `move_package`, `move_attribute`, `reconnect` and the `delete_*` operations. So
are the diagram operations: `create_diagram`, `update_diagram`, `delete_diagram`, `place`, `set_bounds`,
`set_stacking`, `remove_from_diagram`, `hide_connector`, `show_connector`, `add_note`, `set_note_text` and
`link_note` to an element. Deleting an element or package deletes the
diagrams it owns; moving a package moves its diagrams. Kinds EA was not observed writing are refused (the list is in
XMI.md); `preview()` names each. Among them: the sequence-message operations (`show_message`, `set_message_order`: a
package export does not hold the message connectors), `link_note` to a connector, moving an element that owns
diagrams, and a new diagram in a package moved in the same commit. Deletes and reconnects edit the diagram objects
and links they affect, as EA does.

`preview()` lists in `Preview.unwritable` why `commit()` would refuse (the CLI prints it as `cannot write: ...`):
one reason per added or removed record and per column that cannot be written, and the exporter gate; when all of
those pass, the first reason a value cannot be placed in the file. `commit()` then raises `XmiPatchError` and writes
nothing. An EA15 export (provisional exporter) is written, with a `provisional-exporter` warning in
`Preview.warnings`; a stereotype definition an export cannot hold, and the "diagram properties" row of a new
diagram, get an `xmi-not-written` warning there. An export in another XMI format than 2.1 (type 11), or made with a
lossy option, gets an `xmi-format` warning; its writes are refused, except a no-diagrams export's (see
[XMI.md](./XMI.md#formats-and-export-options)). `commit()`
warns of both as a Python `UserWarning`. After a commit the session's baseline is the file as re-read, so the columns EA derives from an
edit (a connector end's label from its role) are current for the next commit. A file from an exporter eaedit has not verified (see [XMI.md](./XMI.md#exporter-gate)) is written only with
`Session.open(..., allow_unverified=True)` or `--allow-unverified` on `eaedit preview`/`eaedit apply`.

## Acceptance checklist in EA

Automated tests cannot prove EA accepts the result. Check once by hand:

1. Copy `tests/data/empty.qea`.
2. Run the example change file:
   `uv run eaedit apply copy.qea docs/examples/eaedit-example.yaml -c docs/examples/eaedit-catalogue.yaml`
3. Open the file in EA.
4. Run Project > Integrity Check with all checks enabled; expect no errors.
5. Confirm that `Engine` and `Controller` show the `Block` stereotype with their catalogue tags (`owner`, `kind`) in the
   Properties window.
6. Confirm that the connector between them appears in the Relationships window.

## For agents

`eaedit-mcp` serves a model to an agent over MCP: exploration, focused sessions, previews, commit or a reviewable
change package. See [MCP.md](./MCP.md).

## Browser UI

`eaedit serve` opens a model in the browser: a lazy model tree, a properties panel, diagram views and editing of the
model through the same operations the library and the agents use.

```sh
uv sync --extra ui                    # FastAPI and uvicorn (already part of the dev group)
uv run eaedit serve model.qea         # prints http://127.0.0.1:8765/?token=...
```

- The URL carries a random access token. The first request sets it as a cookie (named after a hash of the token, so
  two servers on one host do not log each other out), and every `/api` call needs it. Set
  the environment variable `EAEDIT_UI_TOKEN` to use a fixed token instead (the end-to-end tests do). Every write
  (any method but GET) must also carry the header `X-Eaedit: 1`, which a page on another site cannot send: a guard
  against cross-site requests. The browser sends it; a script calling the API must too.
- The server listens on `127.0.0.1` only. `--host` changes that, but anyone who can reach the port and has the token
  can read and edit the model, so use it only on a network you trust. `--url-host` sets the host name in the printed
  URL (default: `--host`, or `localhost` for `0.0.0.0` and `::`). `--port` (default 8765), `-c/--catalogue`,
  `--idl-config` and `--author` work as in the other commands.

### Reading

- The tree shows each kind with its own icon. The Diagrams tab lists every diagram of the model by package. The
  legend (button in the status bar at the bottom) explains every marker the tree, the diagrams and the status chrome use.
- Double-click a diagram in the tree, or click it in the list, to open it. Class, interface, enumeration, data type,
  primitive type and note diagrams are drawn on a canvas; sequence diagrams and diagrams with other element kinds
  show the server-rendered SVG instead. The server builds each box's compartments (visibility signs, «stereotype»
  groups, inherited attributes, hidden or filtered attributes, the notes compartment) and each connector end
  (arrowheads, triangles, diamonds) with the renderer's own code, so the canvas shows what the SVG shows. Diagrams
  drawn on the canvas are edited there (see Diagram editing below); the server-rendered SVG ones are read-only.
- Attributes show a link marker: filled (●) is linked, hollow (○) is unlinked, blank is a primitive type, red is an
  unknown type. Enumeration literals have no type, so they have none.

### Editing

Every selection kind has editable properties. A field commits on Enter or when it loses focus, and Esc reverts it;
notes commit with Ctrl/Cmd+Enter or on leaving the box, since Enter is a new line there. Each commit is one operation.

- **Sessions.** There is no "start editing" step. The first edit opens a session with policy `connected`, focused on
  the package of the edited item, so edits and what they follow into stay in that package or reach out through its
  connectors (see [Sessions, focus and policies](#sessions-focus-and-policies)). A focus chip in the top bar shows
  it; clicking it widens the session to the whole model, keeping its pending changes and policy: the scope is fixed
  when a session opens, so widening re-opens the session and replays its changes (a wider scope allows whatever
  the narrower one did). An edit the focus refuses says so under the field, with a pointer to the focus chip.
  The session is the server's own: a separate MCP agent or CLI process runs its own session over the same working
  file (see below), not the browser's.
- **Pending, commit, discard.** The top bar counts pending changes. Commit asks with the count, then writes the
  model; Discard asks with the count, then drops the session. Both are checked against the server: if operations
  arrived since the page last looked it is refused until you have seen the new count. A commit is refused when the
  file changed underneath: the stale alert offers "Replay my changes onto the new file" (the session is re-opened on
  the file as it is now and its changes replayed) next to Discard. The replay is tried first on a throwaway copy:
  when a change no longer applies, it asks "Replay will keep k of N changes; the rest are saved to <file>. Continue?".
  The full log is kept beside the working file (`working.rejected.yaml`, or `working.rejected-<n>.yaml` so that no
  earlier one is overwritten). Resuming saved changes asks the same way. Widening the focus of a stale session is
  refused until it is replayed.
- **Saved sessions.** The session's changes are saved in the working file after every operation, so they survive a
  restart of the server. A server that finds them offers "Resume N saved changes" and "Discard them" in the top bar;
  until you choose, an edit is refused with a pointer to those buttons (nothing is discarded on its own). A session
  resumed from a change file written before linked associations followed their attributes keeps the old behaviour,
  and a chip ("old change file: link follow-ons off") says so.
- **Undo.** Ctrl/Cmd+Z outside text fields (which keep their own undo) undoes the last operation, but only your own:
  operations carry an actor, `ui` for the browser. If the last logged operation is an agent's or the CLI's, undo is
  refused with a message and nothing is taken back.
- **Revert.** `POST /api/models/{model}/ops/{index}/revert` takes back any one change of the session (`index`
  0-based, as `GET changes` numbers them), the browser's or an agent's, as `Session.revert` does; it answers the
  session info and pushes a `revert` event. The body names the change by the `serial` `GET changes` lists for it
  (`{"serial": 7}`): when the change at that index is another one by now (another tab undid or reverted an earlier
  change, even one with the same name and time), it is a 409 and nothing changes.
  A later change that depends on it refuses the revert with a 400 whose message names that change counting from 1
  and whose `depends_on` is its 0-based index; nothing changes. An index the session does not have is a 404.
  `GET /api/models/{model}/changes` lists the session's changes (index, serial, op, summary, actor, time, what they
  touch). A `batch` is one change, summarised by its operations (`batch: hide_connector ×3`).
- **Live updates.** The server pushes an event for every operation, undo, revert, session open, commit and discard,
  so other tabs show changes without a reload. Items that are new or changed in the session are labelled green or
  amber. An agent over [MCP](./MCP.md) or the CLI runs in a process of its own today, with its own session over the
  same working file: its operations are not pushed to the browser (nor the browser's to it), and both sessions write
  the working file, so edit a model from one of them at a time.
- **Attribute grid.** An owner's attributes are a grid: name, type, multiplicity, link, notes. Enter commits a cell
  and moves down, and Enter on the last row adds a row; Esc reverts a cell, and in the name of a new row that is
  still empty it removes the row (one operation). Pasting rows copied from a spreadsheet adds one attribute per
  line: tab-separated `name`, `type`, `multiplicity`, `notes`, extra columns ignored, a missing name becoming
  `(unnamed)`; a multiplicity that does not parse refuses the whole paste before anything is added. Enumeration
  literals take name and notes only. The link column is a toggle: clicking a hollow ○ runs `link_attribute`, clicking
  a filled ● runs `unlink_attribute`. The "link N" button above the grid links every unlinked attribute that can be.
  Renaming, retyping, changing the multiplicity of or deleting a linked attribute moves its Association too (see the
  follow-on rules under [Operations](#operations)); the operation's `link-followed` and `link-deleted` warnings come
  back with it. A retype that would delete the association (the new type is a primitive, say) asks first: the server
  tries it and takes it back (`POST /ops/preview`, which lists what the operation would delete), and only on OK is it
  sent; on Cancel a session opened just for the preview is discarded again. A type is sent as typed; the server links
  a plain name by eaedit's rule (the owner's package first, else the one element of that name) and sets the
  classifier.
- The UI never creates an attribute or an association by itself: an association comes from the link toggle (or the
  toolbox, below, which only ever runs `connect`), and an attribute from the grid.

### Diagram editing

On a canvas diagram every edit is one operation of the session, with the opening, focus and widening rules above;
Ctrl/Cmd+Z undoes it.

- **Move.** Dragging a shape runs `set_bounds` on release (positions snap to a grid; Esc during the drag puts the
  shape back). **Resize.** A selected shape has handles on its corners and edges (the right edge's above the arrow
  handle); dragging one runs one `set_bounds` on release with the shape's stored rectangle resized (the moved edges
  snap to the grid, never below 20 x 20 px, the left and top never negative; a class EA draws taller than stored keeps
  its stored height unless the handle moves it), and Esc during the drag puts it back. **Rename.** Double-click a shape's name and Enter: `update_element(name=)`.
- **Hide or delete.** Del, Backspace or "Hide from diagram" in the context menu removes the shape from the diagram
  only (`remove_from_diagram`; a connector: `hide_connector`; a bundle of connectors hides each in one `batch`, so
  one undo brings them all back); the element stays
  in the model and on other diagrams. A note belongs to its diagram, so for a note the same keys delete it (a note
  shown nowhere else goes with its last shape). "Delete from model..." in the context menu is the only way to delete
  an element or connector (`delete_element`, `delete_connector`), after a confirmation, and removes it from every
  diagram. Del never deletes from the model.
- **Toolbox.** `GET /api/models/{model}/diagrams/{guid}/toolbox` builds the tools the canvas offers from the
  catalogues, eaedit's connector kinds and the IDL layer, so the client holds no modelling rule: the diagram's
  viewpoint stereotypes, the IDL kinds, plain Class, Interface and Enumeration, a Note, then the connector kinds
  (stereotyped ones in their own section). A tool whose EA storage is not verified yet is marked `?`, and warns as
  its operation does. Pick an element tool and click the canvas: `create_and_place` in the diagram's package at the
  clicked point (`at`), named by eaedit (`NewClass1`, ...) and sized for its kind; pick a note tool: `add_note`
  with empty text. The tool is put down after one use; Esc cancels it.
- **Connect.** Pick a connector tool, click the source then the target: `connect` (a note at either end makes it
  a `link_note`; two notes do nothing). Faster: select a class and drag its arrow handle onto another class for an
  Association, with Shift for a Generalization. Connect never creates an attribute (see `add_attribute_for`).
- **Drag from the tree.** An element dragged from the model tree onto the canvas is placed where it is dropped
  (`place` with `at`); one the diagram already shows is selected instead.
- **Show related.** A shape's "+N" badge (N elements joined to it by connectors the diagram does not show) opens the
  element's properties at that list, and so does selecting the element; "Show" beside one places it (`place`, no position: eaedit finds a free spot,
  and writes the link rows of the connectors whose ends are then both on the diagram).
- **View settings.** "Draw separately on this diagram" (a connector's properties: connectors of one type joining the
  same pair are drawn side by side, with role labels, instead of as one bundle) and "Show element notes on shapes"
  (the diagram's properties) are preferences of this UI, not model content (EA keeps no equivalent for the first,
  and shows notes only on shapes set to show them). They are saved per diagram, by GUID, in
  `<model stem>.eaedit-view.yaml` next to the model (`GET`/`PUT /api/models/{model}/diagrams/{guid}/view`), written
  atomically, never into the `.qea`, and kept across commits. Unknown keys and other diagrams' entries are kept; a
  file that cannot be read is a 400 for these routes and is not overwritten, while the diagram itself is still drawn,
  with the default settings and a `notice` (`DiagramView.notice`) saying why. A change pushes a `view` event.
- **Scope.** A diagram edit the session's focus refuses (an element dropped from another package, say) asks whether
  to widen the focus to the named packages, and on yes widens it and runs the operation once more.

The front end lives in `web/` and is served from the bundle committed in `src/eaedit/ui/static`; see
[CONTRIBUTING.md](./CONTRIBUTING.md#web-ui-development) to work on it.

## Package boundaries

`eaedit` depends on `eacore`. It does not import `eaidl`, except `eaedit.diagrams.render`, which renders diagrams
with eaidl's native diagram extractor and SVG renderer, and `eaedit.mcp.idl`, which generates IDL with eaidl for the
MCP server's IDL diffs; `eaidl` does not import `eaedit`.
