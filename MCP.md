# eaedit-mcp

An [MCP](https://modelcontextprotocol.io) server that lets an agent explore and edit one Enterprise Architect `.qea`
model through [eaedit](./EAEDIT.md). It is generic: it knows no modelling conventions and no workflow. Those belong in
the agent's own instructions (see [docs/examples/AGENTS.example.md](./docs/examples/AGENTS.example.md)).

The server speaks stdio (it is also served over HTTP by `eaedit serve`, see Over HTTP below). It can have several model files open at once (see Models below), each with its own
catalogues, eaidl configs and at most one editing session. The agent sees
qualified names (`Model::Package::Element`, `Element.attribute`) and GUIDs only. Lists are paged: a reply ends with
`… N more (page=K)`, and the agent calls again with that page.

## Install

```bash
uv sync --extra mcp          # in a checkout
pip install "eaidl[mcp]"     # from a package index
```

The MCP SDK is an optional extra, so eaidl and eaedit work without it.

## Run

```bash
eaedit-mcp MODEL.qea [options]      # also: eaedit mcp ...   or   python -m eaedit.mcp ...
```

`python -m eaedit.mcp` needs only the interpreter, so it also works where console-script launchers do not (for
example a virtual environment copied into a container).

An agent host starts this as a subprocess and talks to it over stdio. For opencode running in the same container as
the model, see [docs/examples/opencode.json](./docs/examples/opencode.json): an entry under `mcp` with
`"type": "local"` and the command as a list (opencode also accepts `environment` for the `EAEDIT_MCP_*` variables,
`cwd`, and `timeout` in milliseconds for listing tools, default 5000; the server lists its tools in about a second).
opencode shows the tools with the server name as a prefix (`eaedit_search`, `eaedit_open_session`, ...), and its
`tools` / `agent.<name>.tools` settings can enable them for one agent only. The file follows opencode's
configuration format, not ours; check [opencode's MCP documentation](https://opencode.ai/docs/mcp-servers/) if it
changes. Paths in it are placeholders.

| Option | Environment variable | Meaning |
|--------|----------------------|---------|
| `MODEL` | `EAEDIT_MCP_MODEL` | The `.qea` file or EA XMI 2.1 export (see XMI exports below), the default model. Optional: without it the server starts with no model and the agent opens them with `open_model`. |
| `-c`, `--catalogue` (repeatable) | `EAEDIT_MCP_CATALOGUES` | MDG XML, YAML or `.qea` stereotype catalogue. |
| `--idl-config` (repeatable) | `EAEDIT_MCP_IDL_CONFIGS` | An eaidl config: the default for `idl` and `idl_diff`, and the configs `preview(idl=true)`, commit reports and change packages use. Optional. |
| `--author` | `EAEDIT_MCP_AUTHOR` | Author written on new items. |
| `--timezone` | `EAEDIT_MCP_TIMEZONE` | IANA timezone for timestamps. |
| `--focus` (repeatable) | `EAEDIT_MCP_FOCUS` | Default focus of a session. |
| `--policy` | `EAEDIT_MCP_POLICY` | Default focus policy, how changes outside the focus are treated: `package` (refused outside the focus), `connected` (default; also allows connectors and diagram changes reaching out of it), `advisory` (allowed, with a warning) or `off`. |
| `--out` | `EAEDIT_MCP_OUT` | Output directory, default `eaedit-out` next to the model. |
| `--read-only` | `EAEDIT_MCP_READ_ONLY` | Refuse every edit of `MODEL` (in the environment: `1`, `true` or `yes`). |
| `--allow-unverified` | `EAEDIT_MCP_ALLOW_UNVERIFIED` | Write an XMI from an exporter eacore has not verified (in the environment: `1`, `true` or `yes`). Default off. |

These options describe the startup model; without `MODEL`, all but `--author` and `--timezone` are refused (they
apply to every model opened). An option given on the command line wins over its environment variable. In the environment, list values are separated
by the OS path separator (`:` on Linux), except `EAEDIT_MCP_FOCUS`, which uses `;`.

## Over HTTP

`eaedit serve` ([EAEDIT.md](./EAEDIT.md#browser-ui)) hosts the same tools at `/mcp` over streamable HTTP, on the
browser's session: what an agent stages shows live in the UI, and the other way round. Start it and read the MCP
line it prints:

```bash
uv run eaedit serve model.qea       # MCP (streamable HTTP): http://127.0.0.1:8765/mcp  (Authorization: Bearer <token>)
```

Connect Claude Code with the author token (`EAEDIT_UI_TOKEN` fixes it):

```bash
claude mcp add --transport http eaedit http://127.0.0.1:8765/mcp --header "Authorization: Bearer <token>"
```

- Only the author's bearer token works: a cookie or `?token=` gives 401, the reviewer token 403. The Host and Origin
  must name `--host`, `--url-host`, `localhost` or `127.0.0.1` (http origins only). `--no-mcp` removes `/mcp`, and a
  review-only server has none.
- Ops are logged with the actor `mcp:<clientInfo.name>`; a client without a name is recorded as `mcp`.
  An edit that moves or resizes the shape the agent's last change moved joins that change, and one that takes the
  agent's last change back drops both (see Undo in [EAEDIT.md](./EAEDIT.md#editing)).
  `apply_changes` keeps the actors recorded in the package. `undo` refuses when the last change is a person's
  (`ui`) and not an agent's.
- The author token also reaches `/mcp`: through it `open_model(path=...)`, `apply_changes(path)`, `idl_configs` and
  `out=` read and write any path the server user can. On a non-loopback `--host`, treat the author URL like a
  password, and use `--no-mcp` on shared hosts.
- While an author browser has the model open, `commit`, `discard`, `close_model` (with or without a session) and
  `open_session(resume=true)` on a stale session (a rebase) answer `error: awaiting review in the UI`. Ask the person
  to commit or discard in the browser. A closed author stream still counts for 10 s (the author grace period), so a
  reload does not let the agent in. When the review link is opened in another tab of the same browser, the author tab
  hears of it at once (a `BroadcastChannel`; failing that, when the tab is shown again) and reconnects as a reviewer.
- One ASGI gate applies the `/mcp` rules above (bearer author token only; the reviewer token gets 403) to every
  HTTP request. A WebSocket on `/mcp` is always closed (1008).
- `preview(idl=true)`, `idl`, `idl_diff` and the commit report's IDL are generated off the lock, so the browser stays
  responsive meanwhile. The browser's agent chip counts what an edit touched ("edited N items", "took back its last
  edit", "edited the model").
- The stdio server above is a separate process with its own session; it does not share the browser's.

## XMI exports

`MODEL` (and `open_model`) can also be an EA XMI 2.1 export; the file's content decides, not its extension. Everything
reads as for a `.qea`. A commit writes the XMI in place: property edits (names, aliases, tags, notes, attribute
types and multiplicities, connector ends, dates) and structural ones (creating, deleting and moving elements, packages,
attributes and connectors, adding and removing tags and stereotypes) and diagram ones (creating, editing and
deleting diagrams, placing, moving and removing elements, hiding and showing connectors, notes on diagrams), as far as
eacore can place them exactly; kinds EA was not observed writing, and sequence-message edits, are refused (see
[EAEDIT.md](./EAEDIT.md#xmi-exports)); deletes and reconnects edit the diagram objects and links they affect. `preview` lists every staged change
that cannot be written under an `Unwritable` heading, and `commit` refuses until they are undone. A provisional EA15
exporter adds a `provisional-exporter` warning, and an export in another format than XMI 2.1 (type 11) or with a
lossy option an `xmi-format` warning (also shown by `open_model`, `session_status` and `idl`, before any preview);
commits to it are refused, except to a no-diagrams export (see
[XMI.md](./XMI.md#formats-and-export-options)). On a file from an exporter eacore has not verified, edits can still
be staged and previewed, and `preview` lists the exporter gate under `Unwritable`; only `commit` refuses, unless
`--allow-unverified` (or `allow_unverified=true` on `open_model`) is given. `idl`, `idl_diff` and IDL in `preview`
work on a temporary `.qea` built from the XMI. Diagrams are read from XMI too.

## Tools

Every reply is plain text. A failure is a reply starting with `error:` that says what to do next.

Models:

- `open_model`: open another `.qea` or XMI beside the ones already open, with its own catalogues, eaidl configs, default
  focus and policy, output directory and `name` (default: the file name without extension). `read_only=true` refuses
  every edit (`open_session`, `edit`, `undo`, `discard`, `commit`, `export_changes`, `apply_changes`, `import_svg`),
  for a model you only consult. A relative model path is under the default model's folder; relative catalogue and
  config paths are under the opened model's folder. The output directory defaults to `eaedit-out-<file name>` next
  to the model, or to the one the file had when it was last open in this run. Only the author and timezone carry
  over from the server's options.
- `close_model`: close a model. Its working file stays, so opening it again and `open_session(resume=true)` brings
  staged edits back.
- `models`: the open models, which one is the default, and each one's session.

Every other tool except `operations` takes `model=` (a name from `models`); without it the call goes to the default
model: the one given on the command line, else the first one opened (`open_model(default=true)` moves it). Closing
the default leaves none until another model is opened, and calls without `model=` say which names to pass.

Explore (whole model, no session needed; with a session open they read its working copy, so staged edits show):

- `overview`: the package tree to a depth, with element counts.
- `search`: packages, elements, attributes, connectors and diagrams by name, notes, tags or any of them
  (`field`; substring or `/regex/`), kind, stereotype and package subtree; a match outside the name shows what
  matched.
- `describe`: one thing in compact detail.
- `usages`: where an element is used (attribute types, connectors, diagrams).
- `stereotype`: a stereotype's definition from the catalogues.

Session:

- `open_session`: start editing with a focus (the packages the change belongs in) and a policy.
- `session_status`: focus, policy, operations so far, warnings, whether the model changed underneath.
- `operations`: the edit operations with their parameters. `edit(op, args)` runs one.
- Attribute links: `edit` accepts `link_attribute` (create the Association behind a typed attribute, never the
  attribute itself) and `unlink_attribute`. Behaviour change: `update_attribute` (name, type, lower, upper) and
  `delete_attribute` now also change the Association linked to the attribute (target role, target, an existing
  cardinality, deletion) within the same operation and report each as a `link-followed` warning (a deletion as
  `link-deleted`); `delete_attribute` takes `keep_association=true` to leave the Association. Unlinked attributes behave as before. Working files and
  change packages carry the follow-on level they were recorded at (`follow_ons: 3` in new ones; level 2 files
  predate the operation follow-on, level 1 files predate the element-rename follow-on, files without the key predate
  both) and are resumed and applied with
  exactly that level's rules, as recorded. See [EAEDIT.md](./EAEDIT.md).
- Stereotypes: `edit` accepts `replace_stereotype` (`target`, `old`, `new`) to swap one stereotype for another in a
  single operation (one undo; nothing changes if either half fails). See [EAEDIT.md](./EAEDIT.md#operations).
- Diagrams: `edit` accepts `place`, `set_bounds`, `remove_from_diagram`, `show_connector` and `hide_connector`
  (`place` and `add_note` take `at=[left, top]` for the kind's default size, instead of `rect`), and
  `create_and_place` (`diagram`, `package`, `name`, `type`, `stereotypes`, `rect` or `at`, `label`) to create an element and place it on a diagram in one operation (one undo); without `name` eaedit
  names it `New<label><n>` (first number unused among the package's elements) and logs that name. `add_note`
  (`diagram`, `text`, `rect` or `at`) adds a note to a diagram. See [EAEDIT.md](./EAEDIT.md#operations).
- Sequence diagrams: `edit` accepts `create_message` (`diagram`, `source`, `target`, `kind` `sync`, `async` or
  `reply`, `name`, `order`) to create a message between two lifelines on the diagram (the same one: a self message)
  as EA's GUI writes it; a reply is `PDATA4='1'`, as EA marks a return. `create_and_place` with `type="Sequence"`
  makes a lifeline: 90 wide, from the diagram's top margin down to the other lifelines' bottom, right of the rightmost
  lifeline or note unless `at` gives its left. The diagram's messages stay numbered 1..n when one is created, shown,
  reordered or deleted, and when a lifeline is deleted with its messages. `create_message(operation=...)` and
  `set_message_operation` (`message`, `operation`: GUID or name) bind a message to an operation of its target
  lifeline's classifier (or a class it generalizes) as EA's GUI does; `set_message_arguments` (`message`,
  `arguments`, `assign_to`) sets a bound message's arguments and assign-to; `set_classifier` classifies a lifeline.
  `create_instance_lifeline` (`diagram`, `classifier`, `package`, `name`, `at`) and `place_lifeline` (`diagram`,
  `element`, `at`) make a class a lifeline as an instance or as itself. `add_operand` (`fragment`, `guard`),
  `update_operand` and `delete_operand` (`fragment`, `operand` GUID) edit a combined fragment's operands. Not
  offered: unbinding, arguments on an unbound message, resizing operands, and any of these on an XMI export. An
  operation name is looked up nearest class first and logged as its GUID; an edit that takes a bound message's
  operation away warns `binding-lost` and keeps the message's rows. See
  [EAEDIT.md](./EAEDIT.md#operations).
- Several edits as one: `edit(op="batch", args={"ops": [{"op": ..., "args": {...}}, ...]})` runs them in order as
  one operation (one undo, one revert; if one fails, none stays) and replies `ok` with each one's result (the GUIDs
  the operations returned, in order: `OpResult.results`, which is set only for a batch). A batch cannot hold
  another batch. See [EAEDIT.md](./EAEDIT.md#operations).
- `update_element` also takes `genlinks` (EA's `Parent=X;` / `Implements=X;` text, the aliased type of an IDL
  typedef). Renaming an element with it (`name=`) sets the type text of every attribute typed by it (its classifier)
  to the new name inside the same operation, with a `type-followed` warning in the reply; attributes typed by name
  only are left as they are. At follow-on level 3 the same rename also follows into operation return and parameter
  types (counted in the `type-followed` warning). On an XMI export it does not: each such operation or parameter gets
  a `type-not-followed` warning. On an XMI export `genlinks` is refused for an element already in the file; an element
  created in the session takes it.
- `undo`: take back the last edit. `discard`: drop the session.
- `preview`: what would change per package, warnings and new integrity issues; optionally changed diagrams as text
  (each diagram's first page; its `… N more` line names the `diagram(id=..., page=2)` call for the rest) and the IDL
  diff. Paged like the lists. Packages touched outside the focus are listed in two lines: "allowed under
  connected" (accepted by the policy, e.g. a connector reaching out of the focus) and "would be refused under
  connected" (staged only because the policy is advisory or off); with policy package both say package.
- `commit`: write the model and return the change report, paged: `commit(page=2)` shows the next page of the last
  commit's report and commits nothing.
- `export_changes`: write a change package, leaving the model alone. The reply names the directory and gives one line
  per changed package with counts; `preview` shows the details. Over HTTP its IDL diffs are generated off the
  server's lock, as for `preview(idl=true)`, `idl`, `idl_diff` and `commit`: the package is the session as it was
  when the call came, and an edit made meanwhile is not in it. If another export takes the same name meanwhile, the
  later one is refused unless it passes `overwrite=true`.
- `apply_changes`: replay a change package onto the model in a new session and preview it.

Diagrams:

- `diagram`: compact text of a diagram, staged edits included (what an agent should normally read).
- `diagram_svg`, `import_svg`: the full eaedit SVG, several thousand tokens even for a medium diagram, and staging
  an edited SVG back.

Checks: `check` (integrity issues the session adds, or the model's errors), `idl_diff` and `idl` (see IDL below).

Actors: each logged operation can carry an `actor`, the client that ran it. The browser UI (`eaedit serve`) records
`ui`; operations run through `edit` carry none; an operation that ran under another author also keeps that `author`.
Both are saved in the working file and the change package's `changes.yaml`; the actor is what lets the UI undo only
its own last edit. The `undo` tool takes back the last
operation whoever ran it; only the UI's undo is limited to its own. The UI can also revert any one change,
an agent's included (`Workspace.revert`, [EAEDIT.md](./EAEDIT.md#browser-ui)): the working file is rewritten without
it.

Each session has an id (`Session.session_id`, saved in the working file's header and kept by a resume, a refocus and a
revert; a commit or discard ends it). A change is named by its serial together with it, since a new session numbers
its serials from 1 again; the UI's revert sends both, and refuses a serial from another session.

Nothing is written to the model except by `commit` and by the commit that follows `apply_changes`.

## Change package

`export_changes(name)` writes the directory `<out>/<name>/`:

- `changes.yaml`: the eaedit change file (replayable).
- `report.md`: the change report in Markdown, per package, with links to the diagrams. It reads well pasted into a
  document.
- `diagrams/*.svg`: new and changed diagrams.
- `idl.diff`: with one `--idl-config`; with several, `idl-<config name>.diff` per config.
- `check.txt`: new integrity issues and catalogue warnings.

A name that exists is refused unless `overwrite=true`, and so are the names of the server's own files
(`working.yaml`, `working.rejected.yaml`, `working.rejected-<n>.yaml`, `reports`) and names starting with `.`.
An overwrite replaces the whole directory but keeps the reviewers' comment files in it (`*.comments.yaml`).
`commit` also saves its report as `<out>/reports/<timestamp>.md`, or `<timestamp>-2.md` and so on when a commit
the same second took that name. `commit(page=N)` pages the newest commit's report; while that commit is still
generating its IDL diffs it says so rather than paging the one before. If generating the IDL diffs fails, the model
is still committed, and the report says only its IDL diffs failed.

`apply_changes(path)` takes the package directory (relative paths are under the output directory) or a change file.
It reads only `changes.yaml`: comments a reviewer left in `changes.comments.yaml` (`eaedit serve --review`, see
EAEDIT.md) are ignored and never reach the model. It is all or nothing: if one operation fails, no session is left
open and the error names the operation. New rows carry the change file's author, as with `eaedit apply`. The package
can be applied to a newer copy of the model; then `preview` and `commit`. Outside the server,
`eaedit apply MODEL.qea changes.yaml` does the same.

## When the model changes underneath

EA, a git checkout or the server's own commit may change the file while the agent works. Over shared folders
(VM or container mounts) SQLite locking is not reliable, so the server compares the file's hash instead:

- Explore tools reload their snapshot when the file changed.
- An open session reports the change as stale in `session_status` and in every edit reply (`edit`, `undo`,
  `import_svg`) and in `preview`. `commit` refuses. `open_session(resume=true)` replays the session's edits onto the
  new model, keeping its focus and policy (see below), or `discard`.
- Close the model in EA, or at least do not save in EA, while the agent commits.

## Working change file and resume

Every edit saves the whole operation log to `<out>/working.yaml`, with the session's focus and policy, so a crash or
restart loses nothing. While it holds operations, `open_session` without `resume=true` refuses: use `resume=true` to
continue, or `discard` to drop it. `session_status` shows a saved session left by a restart, or says the file is
unreadable and should be discarded. `commit` and `discard` remove the file.

`open_session(resume=true)` resumes when there is something to resume: a saved working file (after a restart), or an
open session that is stale (the model changed on disk). With neither it opens a fresh session; with an open session
that is not stale it refuses. The resumed session keeps the saved focus and policy unless `open_session` is given new
ones.

A resume replays the operations in order. If one no longer applies, it stops there: the session keeps the operations
before it, the full original log is copied to `<out>/working.rejected.yaml` (`working.rejected-<n>.yaml`, the next free
n, when that exists: no rejected log is overwritten), and the reply names that file, the failing
operation with its arguments, and how many operations followed it.

## IDL

`idl` returns the IDL eaidl generates, from the open session's working copy (staged edits included) or, with no
session, from the model; paged. `idl_diff` returns a unified diff of the IDL before and after the staged changes.
Both take `config`, an eaidl config file (a relative path is under the model's folder), and `overrides`, a JSON
object of eaidl options set over that config's top-level options for this call only, for example
`idl(config="idl.yaml", overrides={"root_packages": ["Messages"], "template": "idl.jinja2"})`. Without `config`
they use the `--idl-config` files, one output per config; with neither, they reply with an error asking for `config`.
An unknown option or a value of the wrong type in `overrides` is an error naming it. So the server needs no restart
to generate with other options.

`preview(idl=true)`, `commit` reports and change packages show the diff for the `--idl-config` files only, each
config with its own diff. The config's database URL is replaced by the server; its `root_packages` apply. eaidl only generates under those roots, so when changed
packages lie outside every root the diff says `changes outside the IDL roots: ...`: an empty diff then does not mean
the change has no effect. An eaidl error is shown as text in place of the diff.

## Review and safety

There are no guards beyond the focus policy and eacore's integrity check on commit. Safety comes from review: look at
the changes in EA, or read the change package, and revert the model file in git if something is wrong.
