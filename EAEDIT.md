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
| Connectors | `connect`, `update_connector`, `reconnect`, `delete_connector`, `link_feature_end` |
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
  anything runs. Returns what each operation returned, in order, as `OpResult.results` (`OpResult.guid` is `None` for a batch).
- `update_*` take column-style fields (`s.update_element(el=..., alias="x")`).
  `update_element` takes `name`, `alias`, `notes`, `status`, `version`, `phase`, `scope`, `complexity`,
  `abstract`, `author`, `keywords`, `multiplicity`, `leaf`, `root`, `active`, `gentype` and `genlinks` (EA's
  `Parent=X;` / `Implements=X;` text: the aliased type of an IDL typedef, a type the model does not hold). On an
  XMI export `genlinks` is refused for an element that is already in the exported file (the writer cannot change
  it: it would stage an edit that never commits); an element created in the session takes it.
- Renaming an element (`update_element(name=)`) also sets the type text of every attribute typed by it (its
  classifier) to the new name, as EA shows them, inside the same operation (warning `type-followed` with the
  count). Attributes typed by name only (no classifier) are left as they are. It runs only in a session at
  follow-on level 2 or higher (see the versioning below), so a change file recorded before it (level 0 or 1) replays without
  it, as recorded.
- At follow-on level 3 the rename also sets the type text of the operation return types and operation parameters
  typed by the element (their classifier); the `type-followed` warning then lists the counts ("type of 1
  attribute(s), 1 operation(s), 1 parameter(s) typed by it set to 'Flex'"). Rows with type text only are left alone.
  On an XMI export operation types are not followed: each operation or parameter typed by the element gets a
  `type-not-followed` warning ("operation types are not writable in this XMI export; 'compute(x)' still names
  'Store'") and keeps its type text; attributes still follow.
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
  are versioned for this by a follow-on level in the header (`Session.follow_ons`, `changefile.follow_on_level`):
  `changefile.save` writes `follow_ons: 3` in every new file. Level 1 files were recorded with these link follow-ons
  but before the element-rename follow-on above (one exception: files written by the development branch between
  the rename follow-on and the level change were recorded WITH the rename follow-on yet say level 1, so replayed at
  level 1 they do not follow the rename; that code was never released, so only such branch-built files are
  affected); a file without the key (level 0) was recorded before either,
  possibly with a manual `delete_connector`, `update_connector` or `reconnect` after the attribute operation. Each
  replays with exactly the rules of its level, so as recorded: at level 0 `delete_attribute` leaves the Association
  as with `keep_association=True` and `update_attribute` touches no connector; at levels 0 and 1 renaming an element
  leaves attribute type text alone, and at levels 0 to 2 it leaves operation and parameter types alone. The session that replays such a file stays at its level and saves with it, so
  its own later operations stay consistent with the file. Replaying a file into a session at another level that
  already has operations is refused, since one file cannot hold both behaviours. `keep_association=True` is the opt-out for
  `delete_attribute` only; renaming, retyping and changing the multiplicity have none.
- `connect` with a stereotype checks both ends against the profile's connector rules and warns, never refuses.
- Connector kinds. The kinds below are verified against EA-made data. Dependency, Realisation, Usage,
  InformationFlow, Instantiation, Nesting, Connector, Trace, ControlFlow, ObjectFlow, Assembly, Delegate and
  StateFlow write what EA writes and no longer warn `unverified-kind`.
  - Trace is stored as an Abstraction carrying the stereotype `StandardProfileL2::Trace` (there is no `Trace`
    Connector_Type) and is drawn `«trace»`. A connector stereotype with no row for its own base type reuses the
    same-named stereotype row of another connector base, as EA does, and then warns `wrong-base-type`.
  - Transition is an alias for StateFlow. Change files that recorded `Transition` replay as StateFlow.
  - Extend and Include are refused ("not verified: Extend/Include connect use cases; not supported yet"); nothing
    is written. Old change files with `connect(type="Extend"/"Include")` now fail to replay with that "not verified"
    error.
  - Aggregation and Composition write Connector_Type `Aggregation` with SubType `Weak` or `Strong` and
    `DestIsAggregate` 1 or 2. Their defaults are not checked against EA-made data, so they warn
    `unverified-default`.
  - ControlFlow, ObjectFlow, Assembly, Delegate and StateFlow between two classes warn `unusual-ends`; there is no
    warning when one end is an Action.
- `link_feature_end(connector, end, attribute=None)` ties an Association end to one of the attributes of the
  element at that end (`connect` takes `source_attribute=` and `target_attribute=` too). It writes
  `LFSP=<attribute guid>R;` (source end) or `LFEP=<attribute guid>L;` (target end) in the connector's StyleEx,
  replacing that end's earlier key and keeping the others; `attribute=None` removes it. The ends stay the classes. It
  refuses a connector that is not an Association and an attribute the end's element does not own. The layout of the
  key comes from a single sample, so it warns `unverified-default`. The browser has no control for it: attribute
  ends stay off in the UI until a sample made in EA's GUI is checked. `delete_attribute` removes the keys that
  name the attribute. `reconnect` drops the feature link of an end it moves to another element (the other end's
  link stays), and so does retyping a linked attribute.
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

An inferred stereotype knows the tags the model's elements carry. Applying it writes the tags most of its uses carry
(a profile's tags, which EA writes when it applies the stereotype: all 24 of nafv4's DataElements have `URI` and
`isEncapsulated`), with a value as default only when more than half of its uses share it. A tag only a few uses carry
(a bound or pattern some elements have) is theirs: it is not written, and in the properties "+ tag" offers it by name.
The properties list only the tags an item has. A stereotype from YAML or an MDG brings all its tags with their
defaults, as EA writes them.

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
| Objects | `place(diagram, element, rect=None, at=None)`, `set_bounds`, `set_stacking`, `remove_from_diagram`, `shift_diagram(diagram, dx=0, dy=0)` |
| Connectors | `show_connector`, `hide_connector` |
| Creating on a diagram | `create_and_place(diagram, package, name=None, type=None, stereotypes=(), rect=None, at=None, label=None)` |
| Notes | `add_note(diagram, text, rect=None, at=None)`, `set_note_text`, `link_note(note, target)` |
| Sequence messages | `create_message(diagram, source, target, kind="sync", name="", order=None, operation=None)`, `show_message(diagram, connector, order=None, offset=None)`, `set_message_order(diagram, connectors)`, `set_message_operation(message, operation)`, `set_message_arguments(message, arguments=None, assign_to=None)` |
| Sequence lifelines and fragments | `place_lifeline(diagram, element, at=None)`, `create_instance_lifeline(diagram, classifier, package=None, name=None, at=None)`, `add_operand(fragment, guard="")`, `update_operand(fragment, operand, guard)`, `delete_operand(fragment, operand)` |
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
- `shift_diagram(diagram, dx, dy)` moves everything on a diagram right and down (px, not negative): every shape and
  note, connector bend points (`Path`) and self-connector boxes (`SCTR.*`); EA's offsets relative to the shapes stay.
  A diagram starts at its top-left corner, so this is how room is made above or left of a drawing (what selecting all
  and moving does in EA). A sequence diagram is refused. Moving the bend points is EA's behaviour when a connector's
  ends move together, not yet checked on a sample EA wrote.
- Elements go on a diagram wherever you place them; `place` without `rect` finds a free spot. A Part is kept inside its
  owner's rectangle (`moved-inside-owner`). `set_bounds` that moves an owner (same size, new position) moves the
  Parts embedded in it on that diagram, and theirs, by the same offset in the same operation, as EA moves embedded
  elements; a resize leaves them where they are (a Part left outside is put back inside on its own next move). An
  owner shown twice holds the Parts inside its rectangle (a Part inside neither belongs to the first). None of this
  applies on a sequence diagram: EA does not embed lifelines, so there a Part's owner neither holds nor moves it, and
  `place` without `rect` does not look for a slot inside the owner. When both ends of a connector are on the diagram its link row is written,
  as the GUI does. A note on a connector is stored as EA does (the note refers to the connector in `PDATA4`, `NType`
  1); `NType` 1 comes from the single hand-made sample, so it warns `unverified-default`. A note on an element gets a
  `NoteLink` from the element to the note. Linking it again returns the existing link (`already-linked`) and writes
  its missing link rows on diagrams showing both ends.
- A sequence message is shown on one diagram: `show_message` refuses a message another diagram shows (the error names
  it). Both ends must be lifelines on the diagram (not a note, text, boundary or fragment). An explicit `order`
  (1..n+1) already taken on the diagram moves that message and the later ones down one, and a message shown again
  leaves its old place first, so the diagram's numbers stay unique. Shown again without an `order`, a message keeps
  its number; `delete_connector` on a message moves the later ones up one, and `delete_element` on a lifeline
  deletes its messages and numbers the diagram's other messages 1..n again in their order (one operation; undo puts
  every row back). `set_message_order` numbers the messages it is given 1..k and the diagram's
  other messages after them, in their stored order. An SVG import shows new messages first, then applies the file's
  order with one `set_message_order` when it ranks the messages differently from the stored numbers (so a file
  numbered with gaps is applied once).
- `create_message(diagram, source, target, kind="sync", name="", order=None)` creates a message from lifeline
  `source` to lifeline `target` (the same one: a self message) and shows it on the sequence diagram, in one
  operation, written as EA's GUI writes one: `Connector_Type` `Sequence`, `PDATA1` `Synchronous` or `Asynchronous`,
  `PDATA4` `1` for a reply (EA's return mark) and `0` otherwise, `PDATA2` `retval=void;`, `PDATA3` `Call`, the
  `PDATA5` offsets, `DiagramID` and `SeqNo`, no link row, and the geometry columns (`PtStartX`, ...) left 0 (a cache
  EA redraws and rewrites on save). `kind` is `sync`, `async` or `reply`. The ends are checked as for
  `show_message`; `order` (1..n+1) puts it there and moves the later messages down one, default last (n+1, counted
  over every message the diagram numbers). With `operation` the message is bound to it, as below, and gets EA's
  `StateFlags` for a bound message (`Activation=0;ExtendActivationUp=0;`); `name` must then be empty.
- A message is bound to an operation as EA's GUI binds one: `Name` is the operation's name and `()`, a connector tag
  `operation_guid` holds the operation's GUID, and the operation gets a tag `ea_guid` naming itself the first time
  any message is bound to it. `set_message_operation(message, operation)` binds (or rebinds) an existing message
  (its `StateFlags` stay). `operation` is the operation's GUID or its name; it must belong to the classifier of the
  message's target lifeline or to a class that classifier generalizes. A name is looked up nearest class first (an
  override in the classifier shadows its parent's operation; a parent's is still bound by GUID), and two operations
  of that name on the nearest class are refused (give the GUID). Both log the operation's GUID, so a replay binds
  the same operation on any base. Under policy `connected` the operation's `ea_guid` tag is a follow-on of a binding
  inside the focus, as a crossing connector is (its class may be outside); policy `package` refuses it. EA was
  recorded binding a void operation without parameters only: an operation with a return value or parameters is
  bound the same way (`PDATA2` stays `retval=void;`) with an `unverified-default` warning.
  The target's classifier is the lifeline's `Classifier` (a Part: else the GUID in `PDATA1`), or the element itself
  when a class is placed as a lifeline; a target without one is refused with a message saying to set one
  (`set_classifier`, which takes a `Sequence` lifeline as EA's GUI does: `Classifier` and `Classifier_guid`).
  `set_message_arguments(message, arguments=None, assign_to=None)` writes the arguments (`StyleEx`
  `paramvalues=42;`) and the assign-to (`PDATA2` `retval=void;retatt=r;`) of a bound message; None leaves one, ""
  removes it (an emptied `StyleEx` is NULL); neither may hold `;`, and an assign-to on a message without `retval=`
  (an API-made one) is written `retval=void;retatt=r;` as EA wrote it. Not offered (not observed in EA): unbinding a
  message, and arguments on an unbound one.
- When an edit takes a bound message's operation away (deleting the operation's class or a package holding it,
  deleting a generalization it came through, `set_classifier` on the target lifeline, `reconnect` or
  `delete_connector`), the message keeps its `Name` and `operation_guid` tag as they are and the edit warns
  `binding-lost` naming the message: what EA does then is not recorded. Its arguments are refused until it is bound
  again; the properties pane says "bound to a missing operation" and keeps it shown in the Operation choice. EA's label size cache in `PDATA5` (`LMT=CX=..`) is not written, as for any message eaedit makes.
  A message named with its brackets (`doIt()`) is drawn with its arguments inside them (`doIt(42)`), on the canvas
  and in the server SVG; the assign-to is not drawn.
- A class becomes a lifeline in two ways, as EA's GUI pastes a class dropped on a sequence diagram:
  `create_instance_lifeline(diagram, classifier, package=None, name=None, at=None)` makes an `Object` element
  classified by it (unnamed unless `name`; in the diagram's package unless `package`; EA's defaults, `GenType`
  Java) with a diagram object whose style is the DUID alone, and `place_lifeline(diagram, element, at=None)` shows
  the class itself (style `NSL=0;BCol=-1;...;pitch=0;`, no `HideIcon`). Both are laid out as a new lifeline (below)
  and go in front of the diagram's other objects (`Sequence` 1, every other one back one, as EA does). Only a class is
  taken (EA was observed with a class only); both are sequence-diagram-only. A lifeline's head names its classifier
  (`: Alpha` for an unnamed instance), on the canvas and in the server SVG.
- A combined fragment's operands are a `t_xref` row `Partitions` holding `@PAR;Name=<guard>;Size=<px>;GUID=..;@ENDPAR;`
  per operand, the bottom one first. `add_operand(fragment, guard="")` adds one at the bottom, 40 px high, with its
  guard as typed (no brackets added), and the fragment grows 40 px on every diagram showing it; the first operand of a
  fragment without any makes the row (with an `unverified-default` warning). `update_operand(fragment, operand,
  guard)` changes that operand's guard only. `delete_operand(fragment, operand)` removes it and gives its height to
  the operand above it, so the fragment keeps its height; the topmost gives its height to the one below and the only
  one deletes the row (both unobserved: `unverified-default`). `operand` is the operand's GUID. A guard cannot hold
  `;`, and a given operand GUID must be unused. Resizing operands (EA's divider drag) is not offered: EA then re-lays out the whole diagram (the other
  fragments, the messages' offsets and the lifelines), which one sample does not pin down.
- None of the operations above (binding, arguments, class lifelines, operands) is offered on an XMI export: they are
  refused before anything is staged (its reader does not read operand rows or operation tags, and its elements have
  no classifier columns); the browser does not offer them there (no drop menu, no Operation, Classifier or Operands
  fields).
- A lifeline is an element of EA type `Sequence` (`create_element` or `create_and_place` with `type="Sequence"`, or
  `Lifeline`), written as EA's GUI wrote one (its `t_object` row is EA's defaults with `GenType` `<none>`; its
  diagram object's style is the DUID alone). Placed on a sequence diagram without `rect`, a `Sequence` element is 90
  wide, starts at the diagram's `SeqTopMargin` (in its `StyleEx`; 50 when unset) and reaches down to the lowest
  bottom of the diagram's other lifelines (60 tall when it is the first); `at` gives only its left (its top is
  ignored), and without `at` it goes 30 px right of the rightmost lifeline or note (a fragment, which spans the
  lifelines, does not count). EA extends every lifeline to the same bottom when it saves.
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
  before its owner or left behind by `set_bounds` resizing the owner, is carried as it is).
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
| `type-followed` | A rename set the type text of the attributes (and, from follow-on level 3, operations and parameters) typed by the renamed element. |
| `binding-lost` | The edit took a bound sequence message's operation away (deleted, or no longer its target's classifier's); the message's rows are kept. |
| `type-not-followed` | A rename left an operation or parameter type of an XMI export, which is not writable there; it still names the old name. |
| `link-followed` | An attribute edit was carried to its linked association (retargeted, role renamed, multiplicity set). |
| `link-deleted` | An attribute edit deleted its linked association, which could no longer follow it. |
| `unusual-ends` | The connector type belongs between activity nodes, ports or states, not two classes. |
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

## Text notation

A package or a diagram can be read and edited as text in a pydantic-style Python notation, 1:1 with the model. The
names are the model's own (type names stay `string` and `long`, tag names stay `min_items`; nothing is translated to
Python types). The text is parsed with Python's `ast`, so errors come with an exact line and column. The code is
`eaedit.text` (`render`, `parse`, `plan`, `notation`, `names`, `profile`); the [text API](#text-api) and the
[browser's text view](#text-views) sit on it, and it works the same from a script:

```python
from eaedit.text import batch_ops, build_package, fingerprints, format_text, parse, plan, profile_for

built = build_package(session, "Model::core::data")   # a package (qualified name or GUID)
text, base = format_text(built), fingerprints(built)
parsed = parse(edited_text, profile_for(session))     # .model, .errors
result = plan(session, "package", "Model::core::data", parsed.model, base)   # runs nothing
session.batch(ops=batch_ops(result.items))            # the items without a conflict, as one operation
```

Two scopes:

- **Package text:** everything the package owns (classes, attributes, notes, stereotypes, tags). Package notes are the
  leading docstring. New classes are created in that package and placed on no diagram.
- **Diagram text:** the elements the diagram shows, grouped by owning package under section markers
  `# %% core.data` (the dotted package path below the model root, or from the root when two packages would share
  one). Diagram notes are the leading docstring. A new class goes into its section's package and is placed on the
  diagram. A class that exists in the section's package but is not on the diagram is an error ("drag it on, or
  rename"). The first comment line (`# package core.data «DataModel» (DataElement implied)`,
  `# diagram X in core.data`) is information only.

### Notation

| Text | Model |
|---|---|
| `"""..."""` at top | package notes (package text) / diagram notes (diagram text) |
| `class X(Struct):` | class with a kind stereotype; the kind words come from the active profile (IDL: `Struct`, `Union`, `Enum`, `Map`) |
| `class X(Base):` | generalization to `Base`; the kind is omitted when it is inherited from `Base` |
| `class X:` | plain class (no kind), e.g. in models without IDL |
| `class X(Enumeration):`, `class X(DataType):` | an element of that EA type, written as the first base |
| `"""..."""` after a header | class notes |
| `a: T` / `a: T \| None` / `a: list[T]` / `a: conlist(T, min_items=1, max_items=5)` | multiplicity 1 / 0..1 / 0..* / 1..5 |
| `"""..."""` on the line after an attribute | attribute notes |
| `a: T = 5` | attribute initial value |
| `a: T = Field(k=v)` | attribute tagged values (`default=` for the initial value) |
| `a: Annotated[T, stereotype("x")]` | attribute stereotypes (the multiplicity goes inside: `Annotated[list[T], stereotype("x")]`) |
| `X = string` / `X = Annotated[string, Field(min_items=3)]` | typedef / typedef with tags (`stereotype("x")` goes in the `Annotated` too) |
| `@stereotype("collapse")` | extra stereotypes on a class (short name when unambiguous, else the full `Profile::Name`) |
| `@tags(k=v)` | class tagged values |
| enum literal: bare `NAME`, or `NAME = 3` | literal / literal with value |
| `del X` | delete class `X` from the model |
| `# read-only: Activity Process «Foo»` | a stub line (below) |
| `# %% core.data` | the start of a package's section in a diagram text |

Values are the model's text: a number in its canonical form is written bare (`= 5`, `min_items=1`), so is a name
(also dotted, e.g. an enum literal as initial value), anything else is a string, and an unset tag value is `None`. A
tag whose name is not a Python name (or is `default`, on an attribute) goes in `**{"my tag": "v"}`.

Types and bases come in three forms:

- **Bare** (`Identifier`, `L7.Message`): a reference, resolved by the [name rules](#rules). A bare name that names no
  element is type text the model does not define (`string`, `long`).
- **Quoted with `::`** (`"Model::core msg::Message"`): a reference by EA qualified name, used where a dotted path
  would need a part that is not a Python name.
- **Any other quoted text** (`"unsigned long"`, `"Identifier"`): raw type text, linked to nothing, even where it
  names an element. The renderer quotes type text that is not linked to a classifier whenever written bare it would
  resolve to an element, so the forms never overlap.

Words the notation uses itself (`Annotated`, `Field`, `conlist`, `list`, `stereotype`, `tags`, `None`, the element
words and the profile's kind words) are never written bare as a name: an element called so is written dotted
(`pkg.Field`) or by qualified name. An element whose own name is not a Python name (or one of whose attributes is
not) is not declared by the text but listed as a stub that says why (`(name is not a Python name)`,
`(attribute 'has space' has no Python name)`). So is every element of a package but the oldest one of each name
(EA allows two classes of one name in a package): `(duplicate name)`, so that the rest of the package stays
editable.

**Stubs.** Elements the notation does not cover (activities, parts, notes, any element type but Class, Enumeration
and DataType, nested elements, child packages) are listed as comment lines
`# read-only: <Type> <name> «stereotypes»`, so that the text is complete but cannot edit them. Leaving a stub line
out changes nothing; a stub line the model does not have is an error.

### Rules

- **Implied stereotypes.** Stereotypes the profile implies are not written: inside a package with the stereotype
  `NAFv4-Core::DataModel`, `NAFv4-Core::DataElement` is implied. A class's kind word stands for its kind stereotype
  (IDL `Struct` = `IDL::idlStruct`). Parsing adds both back, so a new `class X(Struct):` in a NAF data package gets
  `DataElement` and `idlStruct`. The kind words, the implied rules and the typedef and enum stereotypes are data in
  the catalogue (a `text:` section of a catalogue entry with `kind_words`, `implied`, `typedef_stereotypes` and
  `enum_stereotypes`), and the defaults eaedit ships are in `src/eaedit/catalogue/data/text.yaml`; a session's own
  catalogues are merged over them. A kind word whose stereotype no loaded catalogue knows is dropped, so a model
  without IDL reads `Struct` as an ordinary name.
- **Round trip.** Rendering any package or diagram and parsing it back plans nothing; this is tested for every
  package of `tests/data/nafv4.qea`. What the notation does not carry stays as it is while its text item is
  unchanged: an enum literal's type, an attribute's classifier link (a changed type text is resolved again), a
  typedef's `Parent=`/`Implements=` origin, the order of stereotypes and tags. Empty and unset notes and initial
  values read the same.
- **Attribute order** in the text is the attribute order in the model; reordering lines reorders the attributes.
- **Name resolution.** A bare name means the element of that name in the text's own package (the section's), else
  the one element of that name in the model. Where there are several, the text must use the dotted package path (the
  shortest that names exactly one element, e.g. `L7.Message` against `core.message.Message`; the test model has
  both). The renderer writes that form itself; the planner reports an unknown or ambiguous name as an error at its
  position. Only classifiers are accepted as bases and as linked types. A bare type name that names no classifier
  and is no type text the model already uses (an attribute's type, a typedef's base) is kept as type text, with
  the warning "type 'X' is not a class in the model; kept as plain text" (a typo shows up that way); a typedef's
  base gets "unknown-base: 'X' is not a type in the model; kept as text".
- **Missing classes are left alone.** A class the text leaves out stays in the model; only `del X` deletes one
  (`del X` of a name the package does not hold, or one that is also declared, is an error). **Missing attributes
  are deleted**, and so are missing enumeration literals.
- **Rename pairing.** A rename in the text must not become delete + create (GUID, notes and connectors would be
  lost). Of the classes and typedefs of a package that the text leaves out and the new ones it adds, a pair at the
  same position (else the only one of each) is planned as a rename (`update_element(name=)`, with the follow-on
  below). Within a class, a removed and an added attribute (or literal) are planned as a rename of the attribute
  when they are at the same position, else when they are the only ones between the same two attributes the text
  keeps (an attribute inserted above does not break the pairing), else when they are the only ones in the class. The plan item carries a flip the user can turn on: a **class** pair then becomes add-only (the
  new class is created and the old one stays, since only `del X` deletes a class; "as new class (old stays)"), an
  **attribute** pair becomes delete + add ("as delete + add"). When a class is renamed, the attributes typed by its
  old name as text only (no classifier) and the typedefs whose base (`Parent=`/`Implements=`) names it are offered
  as one more item, `retype`, on by default; flipping it leaves them as they are. Attributes typed by classifier
  follow by eaedit's own rename follow-on (see [Operations](#operations)); the rename item says how many and in
  which packages ("also sets type text of 2 attribute(s) in core.message"); attributes the same plan deletes (or
  whose class it deletes) or retypes are not counted. When the session has a focus, its policy refuses (`package`,
  `connected`) and any of those packages is outside the focus, the plan warns "... outside the session focus – widen
  the focus to include <packages> before applying", since the apply would be refused there; under `advisory` and
  `off` it does not warn.
- **Stereotype default tags.** A tag that one of the element's stereotypes defines and that is empty is not written
  in the text (EA adds those itself). Removing a tag a stereotype defines leaves it unset on the element (`set_tag`
  with no value) instead of deleting it; any other removed tag is deleted.
- **Conflicts.** The text carries the model state it was loaded from (`base`: a fingerprint per item, from
  `fingerprints`). A text item equal to its loaded version is not planned, whatever the model did since. An item
  changed in the text whose model item also changed since (or was deleted or renamed since; the notes too) is a
  conflict: it is planned as nothing and listed (unless the text already reads exactly as the model's item now does:
  then there is nothing to overwrite, and it is no conflict). A rename in the text of a class changed in the model since is one
  too. Apply runs everything that is not in conflict as one operation and refuses the rest. The text to go on with
  shows the model as it is now, except that each refused item stays as the user wrote it, with its old base, so it
  is refused again until it is edited against the new model.
- **Errors stop everything.** A text with any error (syntax, an unknown or ambiguous name, a stub the model does not
  have, a changed element type, ...) plans nothing, since a partly read text would delete the attributes it lost.

### Text API

The routes are under `/api/models/{model}/text/{scope}/{guid}` (`scope` is `package` or `diagram`, `guid` the
package's or diagram's GUID; the token and `X-Eaedit` rules are those of the [Browser UI](#browser-ui)).

| Route | Does |
|---|---|
| `GET` | `{text, base, scope, target, kind_words}`: the text and its fingerprints, from the session's working copy when one is open, and the kind words a class header may name in this model (none without the stereotypes they stand for; the browser's cheat sheet lists them). |
| `POST .../plan` | Body `{text, base, flips}` (`base` left out: nothing is checked for conflicts, every difference from the model is planned); answers `{items, errors, conflicts, warnings}`: the plan items (`kind`, `target`, `summary`, `ops`, `line`, `flip`, `flip_label`), the errors (`line`, `col`, `end_line`, `end_col`, `message`, in the units of a Monaco marker), the conflicts (as items, each also with `model_text` (in a plan; the apply's conflicts do not carry the texts), the model's current text of the refused item or null when it is gone, `user_text`, the item as the text has it, and `user_start_line`/`user_end_line`, the lines it spans in the text) and the warnings. Runs nothing. |
| `POST .../apply` | Same body; plans again under the lock and runs every item without a conflict as ONE `batch` operation (actor `ui`: one undo, one revert). Needs a session (409 `no session`; the browser opens one on the package). |

The apply answers `{applied, conflicts, outcome, created, text, model_text, base}`: `applied` the plan items that
ran, `outcome` the batch's (as `POST ops`; `null` when nothing was left to run), `created` the classes and typedefs
created, `model_text` the model's text after the apply, `text` the same with each refused item as the request had it,
and `base` to edit on (a refused item keeps the base the request had). A text with errors is a 400 whose body has a
`detail` summary and `errors`; an operation eaedit refuses (a focus refusal, say) is a 400 as for `POST ops`, with no
`errors`.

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
- A second URL, the **review link**, is printed under the first, as `review link (read-only): http://<host>:<port>/?token=...`.
  It carries a reviewer token (random, or `EAEDIT_UI_REVIEW_TOKEN`; it must differ from the author token) that gives
  read-only access. A reviewer browses the model, opens diagrams and text views, and sees the review screen, but the
  page offers no edit (no toolbox, no Commit or Discard, read-only properties and text) and the server refuses every
  write with 403 `read-only review link`: ops, session, commit, discard, revert, text apply and
  view settings (the role is checked after the body is parsed, so malformed JSON sent as `application/json` is a 422 first, and that reveals nothing). Comments are the one write a reviewer may make. The author cookie name carrying the reviewer token
  does not make an author: each cookie is checked against its own role's token. `GET /api/me` answers
  `{"role": "author"}` or `{"role": "reviewer"}`. A browser holds one role at a time: opening a link replaces the
  cookie of the other role, so the link opened last wins. The CLI adds a hint under the link: with a loopback
  `--host` it is only reachable from this machine (serve with `--host 0.0.0.0`, and `--url-host` to name the machine,
  to share it); otherwise it says other machines that can reach this one can open it.
- **Comments**: author and reviewer alike can comment on a change or on an element from the review screen
  (`GET`/`POST /api/models/{model}/comments`). There are no logins: the browser asks for a display name once and
  keeps it (in its local storage; if that is blocked it asks on every comment). A name is 1 to 100 characters and a
  text 1 to 20000; control and bidi characters are removed, and a name is one line. A file holds 2000 comments, then
  POST answers 409. Comments never go into the model: they are kept in `<model stem>.eaedit-comments.yaml` next to
  the model (`<change file stem>.comments.yaml` next to the change file in a review-only session). A comment on a
  change is tied to the change's serial and the session id, so it stays with that session's change.
- `eaedit serve --review changes.yaml model.qea` reviews a change package (its `changes.yaml`, or the package
  directory) against your copy of the model: the package is replayed into a review-only session, the review screen
  shows its operations, and everyone holding the printed URL is a reviewer (no separate review link). Nothing can be
  edited, committed or discarded, and neither the model nor `working.yaml` is written. A package that no longer
  applies cleanly is replayed up to the failing operation: a banner on the review screen names it ("op N ... failed:
  reason; K later operation(s) not replayed") and the operations before it are reviewed. Comments go to
  `changes.comments.yaml` beside the change file, which `apply_changes` and `eaedit apply` ignore; the package
  banner shows the package name.
- A model opened read-only refuses view settings (`PUT .../view`) as it refuses any write; it used to write the side file. Comments are the exception: a read-only model and a review-only session take them, because they never go into the model. A comments side file that cannot be written is a 409 naming the file.
- **MCP over HTTP.** `eaedit serve` also hosts an MCP server at `/mcp` (streamable HTTP; needs the `ui` extra,
  which includes the `mcp` package), so an agent and the browser work on the same session of a model.
  - Auth is `Authorization: Bearer <author token>` only. A cookie or `?token=` gets 401 (with
    `WWW-Authenticate: Bearer`), and the reviewer token gets 403 `read-only review link`. `/mcp` needs no `X-Eaedit`
    header and sets no cookie. One ASGI gate applies these rules to every HTTP request to `/mcp`; a WebSocket on
    `/mcp` is always closed (1008).
  - A Host or Origin header must name `--host`, `--url-host`, `localhost` or `127.0.0.1` (Origin: `http` only),
    or the request is refused.
  - `--no-mcp` turns it off, and `/mcp` then answers 404. A `--review` server has no `/mcp` either. The CLI prints
    the MCP URL under the others unless one of these applies.
  - The UI and the agents share one session per model, under one lock. Each agent operation records the actor
    `mcp:<clientInfo.name>`, which the review screen shows. The browser shows an "agent <name> edited N item(s)"
    chip that opens the review screen (N counts the items the edit touched; "edited the model" when it named no
    item, "took back its last edit" when it cancelled the agent's previous one), and the model list is refetched when the person opens the model switcher (it is not pushed).
  - While an author browser has the model open, the agent's commit, discard, `close_model` (with or without a session) and
    resume that would rebase a stale session are refused with "awaiting review in the UI": the person in the
    browser decides. Reviewer browsers do not count. A closed author stream still counts for 10 s (the author grace
    period), so a reload or a short network drop does not let the agent in. Opening the review link (or any
    `?token=` link) in a tab tells the browser's other tabs (a `BroadcastChannel`), which ask their role again at
    once; a tab also asks when it is shown again. A tab demoted to reviewer drops its Commit and Revert all and
    reconnects its event stream with its new role, so it no longer counts as an author.
  - Generating IDL for an agent (`preview` with `idl=true`, `idl`, `idl_diff`, the IDL of the commit report and the
    IDL diffs of `export_changes`) runs off the lock on a copy of the session version, so the browser stays
    responsive meanwhile. A package holds the session as it was when `export_changes` was called; an edit made
    while its IDL is generated is not in it.
  - stdio `eaedit-mcp` is unchanged and does not share the browser's session. See [MCP.md](./MCP.md#over-http).
- The server listens on `127.0.0.1` only. `--host` changes that, but anyone who can reach the port and has the token
  can read and edit the model, so use it only on a network you trust. The author token also reaches `/mcp`, and
  through it `open_model(path=...)`, `apply_changes(path)`, `idl_configs` and `out=` read and write any path the
  server user can. On a non-loopback `--host`, treat the author URL like a password, and use `--no-mcp` on shared
  hosts. `--url-host` sets the host name in the printed
  URL (default: `--host`, or `localhost` for `0.0.0.0` and `::`). `--port` (default 8765), `-c/--catalogue`,
  `--idl-config` and `--author` work as in the other commands.

### Reading

- The tree shows each kind with its own icon. The Diagrams tab lists every diagram of the model by package. The
  legend (button in the status bar at the bottom) explains every marker the tree, the diagrams and the status chrome use.
- Double-click a diagram in the tree, or click it in the list, to open it. Every diagram is drawn on a canvas, and the
  header's "Server SVG" toggle shows that tab's diagram as the server draws it (read-only) until clicked again; it is
  not saved. The server builds each box's compartments (visibility signs, «stereotype» groups, inherited attributes,
  hidden or filtered attributes, the notes compartment) and each connector end (arrowheads, triangles, diamonds) with
  the renderer's own code, so on any diagram but a sequence diagram the canvas shows what the SVG shows (for
  sequence diagrams, see below: some lifelines and reordered messages differ). Diagrams are edited on the canvas (see Diagram
  editing below).
  - Classes, interfaces, enumerations, data types and primitive types are class boxes, and so are requirements, which
    the renderer draws like a class (no keyword; their notes compartment when shown). Notes are notes. Any other kind
    (part, state, text, ...) is a generic box with its name and its «stereotypes», or its kind in small text, in the
    renderer's fill; a box with no name shows the first line of its notes instead. A connector type without an end
    marker of its own is a plain line; every line's tooltip names its stereotypes and type (`«trace» Abstraction`).
  - A sequence diagram: parts, classes, actors, objects and EA's own Lifeline elements (stored as Object_Type
    `Sequence`) are lifelines (a head, then a dashed line to the bottom of
    the placement), combined fragments are frames with their operator and name in a tab (behind the lifelines), and
    the messages are arrows between the lifelines in their order (`SeqNo`), labelled as the renderer labels them. The
    canvas lays them out in their order using the renderer's positions: as stored, each is where the renderer draws
    it, and reordered messages take those places in their new order. That layout is the canvas's assumption, not what
    EA does (EA's own layout after a reorder or a moved lifeline has not been observed yet). Dragging a message up or
    down and dropping it between two others runs one `set_message_order`, which writes `SeqNo` only; so when the
    stored positions no longer fit the order or the lifelines the diagram shows a notice, and the Server SVG still
    draws the old positions. A message has no "Hide" (it is not shown through a link row), only "Delete from
    model...", and Del does nothing to it. A lifeline moves and resizes like any shape, and its messages follow it.
    A reply (return) message is drawn with a dashed line, on the canvas and in the server SVG; its head is the one
    every message gets (on the canvas a filled head; in the server SVG filled in EA's detail style): a message is a reply when its `PDATA4` is `1` (EA's return mark), whatever its
    `PDATA1` says. A message EA has not laid out yet (no stored place: made through EA's API or by eaedit) is drawn
    40 px below the one before it, the first of all 40 px below the lifelines' heads, and the lifelines are drawn
    down to 40 px below the last message (nothing is written; EA lays them out and extends the lifelines when it
    saves). The canvas and the server SVG draw them the same way; the notice above shows only when they differ.
  - The toolbox creates lifelines and messages (see Toolbox and Connect below). A class dragged from the tree onto a
    sequence diagram opens a menu: "As instance" (`create_instance_lifeline`) or "As link" (`place_lifeline`), one
    operation each; the choices come from the view (`drops`). Any other element dropped there is refused, as is the
    browser's own `place` of it (only a class was observed in EA). eaedit's own `place` still puts any element on a
    sequence diagram (the SVG import and agents use it). The properties pane of a message offers its target
    classifier's operations (Operation), and once bound its Arguments and Assign to; a lifeline (EA's Lifeline or an
    instance) offers a Classifier from the model's classes; a combined fragment lists its Operands top to bottom
    (edit a guard, ✕ to delete, a guard typed in the last row adds one at the bottom). The canvas draws a fragment's
    operands as the server SVG does: dashed dividers and the guards in brackets. Not offered: resizing operands,
    unbinding a message, arguments on an unbound message. There is no room to make
    above or left of a sequence diagram (`shift_diagram` refuses it, because the messages' positions are on the
    connectors): a shape moved past its corner is refused.
- Attributes show a link marker: filled (●) is linked, hollow (○) is unlinked, blank is a primitive type, red is an
  unknown type. Enumeration literals have no type, so they have none.
- An element's properties list its connectors right under its attributes. The Connectors list names the class at
  each end of every connector, with its role and multiplicity; the other class is a link, and a row opens the
  connector.
- **Diagrams** (element, attribute and connector properties) lists the diagrams that show the item, by package then
  name: an attribute's are its owner's, a connector's those showing both ends where it is not hidden. Click one to
  open it. "on no diagram" when none does.
- Following a link in the properties (a package, an owner, a related class) selects that item and expands the tree
  down to it, scrolling its row into view.
- The top bar's theme switch cycles Auto (follows the system's light or dark setting), Light and Dark; the browser
  remembers the choice.
- A connector's Source and Target name the element at each end. An Association end linked to one of that element's
  attributes (EA's "Link to Element Feature", see `link_feature_end`) shows it as `Class.attribute`; both parts open
  their item.

### Editing

Every selection kind has editable properties. A field commits on Enter or when it loses focus, and Esc reverts it;
notes commit with Ctrl/Cmd+Enter or on leaving the box, since Enter is a new line there. Each commit is one operation.

- **Sessions.** There is no "start editing" step. The first edit opens a session with policy `connected`, focused on
  the package of the edited item, so edits and what they follow into stay in that package or reach out through its
  connectors (see [Sessions, focus and policies](#sessions-focus-and-policies)). A focus chip in the top bar shows
  it; clicking it widens the session to the whole model, keeping its pending changes and policy: the scope is fixed
  when a session opens, so widening re-opens the session and replays its changes (a wider scope allows whatever
  the narrower one did). An edit the focus refuses says so under the field, with a pointer to the focus chip.
  The session is the server's own, shared with agents connected to `/mcp` (see MCP over HTTP above): a separate
  stdio MCP agent or CLI process runs its own session over the same working file (see below), not the browser's.
- **Pending, commit, discard.** The top bar counts pending changes; the count opens the review. Commit asks with the count, then writes the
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
  resumed from a change file written at an older follow-on level keeps that level's behaviour, and a chip says so
  ("old change file: follow-ons off" for level 0, "old change file: rename follow-on off" for level 1, "old change
  file: operation types don't follow" for level 2).
- **Undo.** Ctrl/Cmd+Z outside text fields (which keep their own undo) undoes the last operation, but only your own:
  operations carry an actor, `ui` for the browser. If the last logged operation is an agent's or the CLI's, undo is
  refused with a message and nothing is taken back. Moving or resizing the same shape again right after is not
  another change: it joins the last one (the log keeps its first serial and its new rect), so a shape dragged five
  times is one change, and one undo puts it back where the first drag started. A change by someone else, or to another
  shape, in between starts a new one; replaying a log never joins changes. A change that takes the last one back
  (a shape placed then taken off, a name changed and changed back, a shape moved back where it was), by the same
  person, drops both: nothing is left to review, as after an undo. An agent's edits over MCP join and cancel the same
  way among themselves; replays, previews and imports log every operation as it ran.
- **Revert.** `POST /api/models/{model}/ops/{index}/revert` takes back any one change of the session (`index`
  0-based, as `GET changes` numbers them), the browser's or an agent's, as `Session.revert` does; it answers the
  session info and pushes a `revert` event. The body names the change by the `serial` and the `session_id` `GET changes` lists for it
  (`{"serial": 7, "session_id": "..."}`): a session id names a session until a commit or discard ends it (the next
  one numbers its serials from 1 again, and is another id), so a list from an earlier session cannot revert in a later
  one. When the session is another one, or the change at that index is another one by now (another tab undid or
  reverted an earlier change, even one with the same name and time), it is a 409 and nothing changes.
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
  toolbox, below, whose connector tools run `connect`, or `create_message` on a sequence diagram), and an attribute
  from the grid.

### Diagram editing

On a canvas diagram every edit is one operation of the session, with the opening, focus and widening rules above;
Ctrl/Cmd+Z undoes it.

- **Move.** Dragging a shape runs `set_bounds` on release (positions snap to a grid; Esc during the drag puts the
  shape back). **Resize.** A selected shape has handles on its corners and edges (the right edge's above the arrow
  handle); dragging one runs one `set_bounds` on release with the shape's stored rectangle resized (the moved edges
  snap to the grid, never below 20 x 20 px; a class EA draws taller than stored keeps
  its stored height unless the handle moves it), and Esc during the drag puts it back. **Past the corner.** A diagram
  starts at its top-left corner. A shape moved or resized past it is shown where you drop it, and, where the diagram
  view says room can be made (`can_make_room`; false on a sequence diagram), the release makes room: one `batch` shifts the whole diagram right and down (`shift_diagram`) so the shape lands 8 px inside the
  corner, then places it. The view moves with it, so nothing seems to jump, and one undo takes it all back. A
  toolbox click or a drop from the tree past the corner makes room the same way before creating or placing there;
  where no room can be made the click or drop goes to the server as it is, which takes or refuses the point (a
  lifeline clicked above the heads still starts at the top margin). **Rename.** Double-click a shape's name and Enter: `update_element(name=)`.
- **Hide or delete.** Del, Backspace or "Hide from diagram" in the context menu removes the shape from the diagram
  only (`remove_from_diagram`; a connector: `hide_connector`; a bundle of connectors hides each in one `batch`, so
  one undo brings them all back); the element stays
  in the model and on other diagrams. A note belongs to its diagram, so for a note the same keys delete it (a note
  shown nowhere else goes with its last shape). "Delete from model..." in the context menu is the only way to delete
  an element or connector (`delete_element`, `delete_connector`), after a confirmation, and removes it from every
  diagram. Del never deletes from the model.
- **Toolbox.** `GET /api/models/{model}/diagrams/{guid}/toolbox` builds the tools the canvas offers from the
  catalogues, eaedit's connector kinds and the IDL layer, so the client holds no modelling rule: the diagram's
  viewpoint stereotypes, the IDL kinds, plain Class, Interface and Enumeration (and Requirement on a Logical diagram
  or one that already shows a Requirement; the toolbox is fetched again after each change), a Note, then the
  connector kinds
  (stereotyped ones in their own section). The server says which sections start folded (`ToolSection.folded`): the
  connector sections, since the arrow handle draws the common two; the user can unfold them. A sequence diagram
  offers its own toolbox: Lifelines (Lifeline: `create_and_place` with `type="Sequence"`), Messages (Message, Async
  message and Reply: connector tools that run `create_message` with `kind` `sync`, `async` or `reply`; open, since
  no handle draws a message) and Basic (Note). A tool whose EA storage is not verified yet is marked `?`, and warns as
  its operation does. A tool whose connector has unusual ends (control flow, object flow, assembly, delegate, state
  flow) carries an amber `!` whose title is the server's warning (`warns`). Pick an element tool and click the canvas: `create_and_place` in the diagram's package at the
  clicked point (`at`), named by eaedit (`NewClass1`, ...) and sized for its kind; pick a note tool: `add_note`
  with empty text. A Requirement's row is EA's (REQ-1 in `nafv4-probe5-before.qea`); its placement takes the GUI
  form eaedit writes for a Class, and its default size (90 x 70, a class's) is unverified: EA's API placed REQ-1 at
  120 x 70, and EA's GUI default for a Requirement has not been observed. Default sizes are not warned as
  unverified, a Requirement's included; only storage that is (see `?` above). The tool is put down after one use; Esc
  cancels it.
- **Connect.** Pick a connector tool, click the source then the target: `connect` (a note at either end makes it
  a `link_note`; two notes do nothing). A message tool on a sequence diagram works the same way, on the lifelines'
  heads or lines: click the source lifeline then the target (the same one twice: a self message) for one
  `create_message`; the server refuses an end that is not a lifeline. The new message is drawn at its order after the
  view refreshes. Faster: select a class and drag its arrow handle onto another class for an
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

### Text views

A package or a diagram can be edited as text in the [notation](#text-notation) above. "Open package text" in a
package's properties opens its text, and "Diagram text" in the header of a canvas diagram's group opens the shown
diagram's, each in a tab of its own (`<name> · text`).

- The text is in a Monaco editor (Python highlighting) bundled with the app: nothing is loaded from the network, so
  it works offline. It loads with the first text opened, as a chunk of its own.
- Beside the editor, "Changes from text" shows what Apply would do, planned by the server a moment after each edit
  (`POST .../plan`): the planned items (added, changed and deleted marked differently), the errors (also as markers
  in the editor, at their position), warnings and conflicts, and a cheat sheet of the notation (with the model's
  own kind words; none for a model without them). Nothing is synced
  live: the text is applied only on **Apply** or **Ctrl/Cmd+Enter** (in the editor or the panel), as one change of
  the session (one undo). Apply is disabled while there is an error or nothing to apply. The session opens on the
  package (for a diagram text, the diagram's package), and the focus widens on a yes, as for any edit. The result
  line says what was applied and, for new classes, that they were placed on the diagram (diagram text) or can be
  dragged from the tree onto one (package text).
- A rename pair shows a button for its flip ("as new class (old stays)", "as delete + add", "as rename", "turn
  off"/"turn on"): it plans the text the other way.
- **Reload** throws the edits away and loads the model's text. A text without edits follows the model: a change by
  another actor, an undo or a reconnect reloads it. Over an edited text the panel only says "model changed; Reload
  to see it"; the edits stay, and Apply reports what changed under them as conflicts.
- Conflicts are not applied, and the editor keeps the user's text for them (the rest shows the model as it is now);
  the panel says how many items were not applied and that Reload shows the model's version. Each conflict the
  model still has gets **Compare**: a read-only side-by-side (Monaco's diff editor, in the text chunk) of the model's
  current version of the item and the text's. **Take model's** there replaces the item's lines in the editor with the
  model's as one undoable edit (it is offered while the text is as planned); the item then reads as the model and is
  no longer a conflict. Comments between items stay. In two rare layouts (a comment between a typedef and its
  docstring, or between a class and its read-only stub after the body) the comment ends up just after the item;
  comments between a class's members are replaced with the rest of the class.
- A tab with edits not applied is marked with a dot, and closing it, or switching the model, asks first. So does
  reloading or closing the page (the browser's own "leave site?" prompt); leaving anyway discards the edits.

### Review

The top bar's **Review...** button opens the review screen, a tab "Δ Review N" (N pending changes). It reads the
session the author is editing and refreshes with every change.

- **Change list**, grouped by element: each group shows the element's name, icon and whether the session made it
  new, modified or deleted (a deleted element keeps its original name). Each change shows what it did, who and when,
  and its comment count; a glyph gives the kind (`+` added, `−` deleted, `~` changed; `⊕ ⊖ ↔` in a layout group),
  which the server decides. A change that names no item is in a "Model" group. **Revert** (author only) takes that one change back; if a later change depends on it, the server
  refuses and names that change. It sends the change's serial and the session id, so a serial of another session is refused.
- **What it changed.** A change's row names, under its summary, what it wrote besides its own item's row ("+2 tags ·
  +1 placement", "~1 attribute elsewhere"). Picking it lists every row it wrote, its item's first: what (element,
  attribute, connector, tag, stereotypes, placement, line, ...), its name, and the fields before → after (a tag's
  value when added or deleted); rows of other items (follow-ons) are marked "also". Each change's "after" is the row
  as the next change of it found it, so two renames show each step.
- **Layout** changes (those that only move, resize, place, hide or stack shapes and lines on one diagram, as the
  rows they changed show) are one group per diagram, "Layout of <diagram>", folded to its change count until opened.
  A group of several changes has **Revert group** (author only): after a confirmation it reverts them newest first,
  and stops at one a later change depends on (its message shows under it).
- Picking a change rings its element on the open diagrams and lists the diagrams it touches (from the change's own
  journal, not a scan): click one to see it in **Before / After**, or Open it. Before is the session's own start, not
  the file on disk. Side by side, or overlay (after over before, with an opacity slider); both sides pan and zoom
  together. The server marks added (green), changed (amber) and removed (red) shapes and lines; with a change picked
  only that change's items are marked. A diagram missing on one side says so. Every diagram type is drawn on the canvas, sequence diagrams included: their
  lifelines are shapes and their messages lines, marked like the others.
- **Generated IDL** (with `--idl-config`): the properties of an element or attribute show the IDL eaidl generates for
  it (from the first config only; the response names that config), and the review shows an IDL diff per config. Its "before" is the model file as it is on disk, not the session start as in the diagram review, so if the file changed on disk during the session the IDL diff can include those changes. The server caches each result per
  session version and generates outside the app lock, so editing and reading go on while it runs; concurrent asks
  for the same result share one run. An eaidl error is shown as text in place of the IDL, and the rest of the
  review keeps working.
- **Issues and warnings**: the integrity issues and catalogue warnings the commit would report, and packages the
  changes reach outside the focus.
- **Commit** and **Revert all** (Discard: every pending change taken back) are in the footer (author only), with the
  same guards as the top bar, and the stale alert when the file changed underneath. Changes saved by an earlier run
  of the server get their own footer row: **Resume them** or **Discard them**, as in the top bar.

The front end lives in `web/` and is served from the bundle committed in `src/eaedit/ui/static`; see
[CONTRIBUTING.md](./CONTRIBUTING.md#web-ui-development) to work on it.

## Package boundaries

`eaedit` depends on `eacore`. It does not import `eaidl`, except `eaedit.diagrams.render`, which renders diagrams
with eaidl's native diagram extractor and SVG renderer, and `eaedit.mcp.idl`, which generates IDL with eaidl for the
MCP server's IDL diffs; `eaidl` does not import `eaedit`.
