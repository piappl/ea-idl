"""Command line interface: ``eaedit``."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import click
import sqlalchemy as sa
import yaml

from eacore.backends import XmiPatchError
from eacore.backends.sql import ConcurrentModificationError, NotAnEaRepositoryError, RepositoryLockedError
from eacore.catalogue import AmbiguousStereotype, save_yaml_all
from eaedit.catalogue import load_catalogues
from eaedit.catalogue.merge import by_profile
from eaedit.changefile import replay
from eaedit.diagrams.svg import export_svg, import_svg
from eaedit.errors import CommitRefusedError, EaeditError
from eaedit.scope import POLICIES
from eaedit.session import Session

EXISTING = click.Path(exists=True, dir_okay=False)


def _line(exc: BaseException) -> str:
    text = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    return text + "".join(f" ({note})" for note in getattr(exc, "__notes__", []))


@contextmanager
def _errors() -> Iterator[None]:
    """Turn expected failures into a one-line ``click`` error instead of a traceback."""
    try:
        yield
    except CommitRefusedError as exc:
        for issue in exc.issues:
            click.echo(f"{issue.severity:7} {issue.rule:20} {issue.message}", err=True)
        raise click.ClickException(_line(exc)) from None
    except (EaeditError, AmbiguousStereotype, RepositoryLockedError, ConcurrentModificationError, XmiPatchError) as exc:
        raise click.ClickException(_line(exc)) from None
    except NotAnEaRepositoryError as exc:
        raise click.ClickException(f"{exc}: not an Enterprise Architect repository (no t_object table)") from None
    except sa.exc.DatabaseError as exc:
        reason = str(exc.orig) if exc.orig is not None else str(exc).splitlines()[0]
        raise click.ClickException(f"cannot read database: {reason}") from None
    # A wrongly typed argument in a change file fails inside the operation; still one line, not a traceback.
    except (yaml.YAMLError, ValueError, TypeError, KeyError, OSError) as exc:
        raise click.ClickException(_line(exc)) from None


@click.group()
def cli() -> None:
    """Edit Enterprise Architect repositories through change files and stereotype catalogues."""


@cli.group()
def catalogue() -> None:
    """Build and inspect stereotype catalogues."""


@catalogue.command("build")
@click.argument("sources", nargs=-1, required=True, type=EXISTING)
@click.option("-o", "--output", required=True, type=click.Path(dir_okay=False), help="YAML file to write.")
def catalogue_build(sources, output) -> None:
    """Merge MDG XML, .qea (inferred) and YAML SOURCES into one catalogue per profile."""
    with _errors():
        merged = by_profile(load_catalogues(sources))
        save_yaml_all(merged, output)
    click.echo(f"{len(merged)} profile(s), {sum(len(c.stereotypes) for c in merged)} stereotype(s) -> {output}")


@catalogue.command("show")
@click.argument("source", type=EXISTING)
@click.argument("stereotype", required=False)
def catalogue_show(source, stereotype) -> None:
    """List a catalogue's stereotypes, or show one with its inherited tags and constraints."""
    with _errors():
        catalogues = load_catalogues([source])
        if stereotype is None:
            for fq in catalogues.fqnames():
                definition = catalogues.stereotype(fq)
                applies = ", ".join(catalogues.resolved(fq).applies_to)
                click.echo(
                    f"{fq}" + (" (abstract)" if definition.abstract else "") + (f"  [{applies}]" if applies else "")
                )
            return
        resolved = catalogues.resolved(stereotype)
        if resolved is None:
            raise click.ClickException(f"no stereotype {stereotype!r} in {source}")
    definition = resolved.definition
    click.echo(resolved.fqname + (" (abstract)" if definition.abstract else ""))
    click.echo(f"  source: {resolved.source.kind} {resolved.source.file}".rstrip())
    click.echo(f"  applies to: {', '.join(resolved.applies_to) or '-'}")
    if definition.generalizes:
        click.echo(f"  generalizes: {', '.join(definition.generalizes)}")
    for tag in resolved.tags:
        details = [f"type={tag.type}" if tag.type else "", f"default={tag.default!r}" if tag.default else ""]
        details.append(f"values={','.join(tag.values)}" if tag.values else "")
        click.echo(f"  tag {tag.name} {' '.join(d for d in details if d)}".rstrip())
    for constraint in resolved.constraints:
        click.echo(f"  constraint {constraint.role}: {constraint.target}")


def _session_options(fn):
    fn = click.option(
        "--policy", type=click.Choice(POLICIES), default="connected", show_default=True, help="Scope policy."
    )(fn)
    fn = click.option(
        "--author",
        help="Record this author for every operation, instead of the change file's and the per-operation ones.",
    )(fn)
    fn = click.option(
        "--allow-unverified",
        is_flag=True,
        help="Write an XMI export from an exporter eaedit has not verified (check the import in EA).",
    )(fn)
    fn = click.option("--focus", "focus", multiple=True, help="Package (qualified name or GUID) to keep edits in.")(fn)
    fn = click.option("-c", "--catalogue", "catalogues", multiple=True, type=EXISTING, help="YAML, MDG XML or .qea.")(
        fn
    )
    fn = click.argument("changes", type=EXISTING)(fn)
    return click.argument("model", type=EXISTING)(fn)


def _report(session: Session, out: str | None = None, render: bool | None = None) -> None:
    preview = session.preview(render=render)
    click.echo(preview.report)
    allowed = [name for name in preview.outside_focus if name not in preview.refused_outside]
    if allowed:
        click.echo(f"outside the focus, allowed under {preview.judged_by}: {', '.join(allowed)}")
    if preview.refused_outside:
        click.echo(
            f"outside the focus, would be refused under {preview.judged_by}: {', '.join(preview.refused_outside)}"
        )
    for issue in preview.new_issues:
        click.echo(f"new issue: {issue.severity} {issue.rule} {issue.message}")
    for warning in preview.warnings:
        click.echo(f"warning: {warning}")
    for reason in preview.unwritable:
        click.echo(f"cannot write: {reason}")
    if out and preview.diagrams:
        folder = Path(out)
        folder.mkdir(parents=True, exist_ok=True)
        used: set[str] = set()
        for rendered in preview.diagrams.values():
            # A diagram name is free text: keep it a plain file name, and keep two diagrams of one name apart.
            stem = "".join("_" if c in '/\\:*?"<>|' else c for c in rendered.name).strip() or "diagram"
            name, count = stem, 1
            while name.lower() in used:
                count += 1
                name = f"{stem} ({count})"
            used.add(name.lower())
            (folder / f"{name}.svg").write_text(rendered.svg, encoding="utf-8")
            click.echo(f"diagram: {folder / f'{name}.svg'}")


def _replayed(model, changes, catalogues, focus, policy, author, allow_unverified, out=None, render=None) -> Session:
    session = Session.open(model, focus=focus, policy=policy, catalogues=catalogues, allow_unverified=allow_unverified)
    replay(session, changes, author=author, author_wins=True)  # an explicit --author is what the rows record
    _report(session, out, render)
    return session


@cli.command()
@click.option("--out", type=click.Path(file_okay=False), help="Folder for an SVG of each diagram the changes touch.")
@_session_options
def preview(model, changes, catalogues, focus, policy, author, allow_unverified, out) -> None:
    """Replay CHANGES on a working copy of MODEL and print what would change; MODEL is not written."""
    with _errors():
        # Diagrams are rendered only to be written: without --out the SVGs would be thrown away.
        _replayed(model, changes, catalogues, focus, policy, author, allow_unverified, out, render=bool(out))


@cli.command()
@_session_options
def apply(model, changes, catalogues, focus, policy, author, allow_unverified) -> None:
    """Replay CHANGES on MODEL and commit them; exit status 1 if the commit is refused."""
    with _errors():
        session = _replayed(model, changes, catalogues, focus, policy, author, allow_unverified, render=False)
        committed = session.commit()
    total = len(committed.inserts) + len(committed.updates) + len(committed.deletes)
    click.echo(f"committed {total} change(s) to {model}")


@cli.group()
def diagram() -> None:
    """Export a diagram as eaedit SVG, or import an edited one."""


@diagram.command("export")
@click.argument("model", type=EXISTING)
@click.argument("diagram")
@click.option("-o", "--output", required=True, type=click.Path(dir_okay=False), help="SVG file to write.")
@click.option("-c", "--catalogue", "catalogues", multiple=True, type=EXISTING, help="YAML, MDG XML or .qea.")
def diagram_export(model, diagram, output, catalogues) -> None:
    """Write DIAGRAM (qualified name or GUID) as eaedit SVG."""
    with _errors():
        session = Session.open(model, policy="off", catalogues=catalogues)
        svg = export_svg(session, diagram)
        Path(output).write_text(svg, encoding="utf-8")
    click.echo(f"{diagram} -> {output}")


@diagram.command("import")
@click.argument("model", type=EXISTING)
@click.argument("svg", type=EXISTING)
@click.option("--owner", help="Package (qualified name or GUID) for a new diagram, when the file names none.")
@click.option("--apply", "apply_", is_flag=True, help="Commit the changes; without it they are only previewed.")
@click.option("--out", type=click.Path(file_okay=False), help="Folder for an SVG of each diagram the import changes.")
@click.option("--policy", type=click.Choice(POLICIES), default="connected", show_default=True, help="Scope policy.")
@click.option("--focus", "focus", multiple=True, help="Package (qualified name or GUID) to keep edits in.")
@click.option("-c", "--catalogue", "catalogues", multiple=True, type=EXISTING, help="YAML, MDG XML or .qea.")
@click.option("--author", help="Record this author.")
def diagram_import(model, svg, owner, apply_, out, policy, focus, catalogues, author) -> None:
    """Stage the difference between SVG (eaedit SVG) and its diagram; commit it with --apply."""
    with _errors():
        session = Session.open(model, focus=focus, policy=policy, catalogues=catalogues, author=author)
        import_svg(session, Path(svg).read_text(encoding="utf-8"), owner=owner)
        if session.changes().is_empty():
            click.echo("no changes")
        _report(session, out, render=bool(out))
        if apply_ and not session.changes().is_empty():
            committed = session.commit()
            total = len(committed.inserts) + len(committed.updates) + len(committed.deletes)
            click.echo(f"committed {total} change(s) to {model}")


@cli.command(
    "mcp",
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True, "help_option_names": []},
    add_help_option=False,
)
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
def mcp(args) -> None:
    """Serve a model to an agent over MCP (stdio): the same as eaedit-mcp ARGS (see eaedit mcp --help)."""
    try:
        from eaedit.mcp.server import main
    except ModuleNotFoundError as exc:
        if exc.name != "mcp" and not (exc.name or "").startswith("mcp."):
            raise
        raise click.ClickException("the MCP server needs the mcp extra: pip install 'eaidl[mcp]'") from None
    main(list(args))


@cli.command("serve")
@click.argument("model", type=EXISTING)
@click.option("-c", "--catalogue", "catalogues", multiple=True, type=EXISTING, help="YAML, MDG XML or .qea.")
@click.option("--idl-config", "idl_configs", multiple=True, type=EXISTING, help="eaidl config for the IDL layer.")
@click.option("--host", default="127.0.0.1", show_default=True, help="Address to listen on.")
@click.option("--port", default=8765, show_default=True, type=int, help="Port to listen on.")
@click.option(
    "--url-host",
    help="Host name in the printed URL (default: --host, or localhost when that is 0.0.0.0 or ::).",
)
@click.option("--author", help="Record this author.")
@click.option(
    "--review",
    "review",
    type=click.Path(exists=True),
    help="Review this change package (directory or change file) against MODEL, read-only: nothing is written.",
)
@click.option("--no-mcp", is_flag=True, help="Do not serve the MCP endpoint (/mcp) for agents.")
def serve(model, catalogues, idl_configs, host, port, url_host, author, review, no_mcp) -> None:
    """Serve MODEL to a browser UI; open the printed URL (it carries the access token).

    A second URL, the review link, gives read-only access: send it to a colleague who reviews the changes (serve
    on a non-loopback --host for it to be reachable from other machines). The tokens are random unless the
    environment variables EAEDIT_UI_TOKEN and EAEDIT_UI_REVIEW_TOKEN are set.

    With --review, the change package is replayed onto MODEL in a review-only session: the URL is read-only for
    everyone (comment, but no edit, commit or discard) and neither MODEL nor its working file is written.
    Comments go next to the package's change file.

    Agents connect to the same session at the printed MCP URL (streamable HTTP), sending the author token as
    "Authorization: Bearer <token>": their edits show in the browser as they make them, and while a browser with
    the author link watches the model, committing or discarding is left to it. Not with --review or --no-mcp.
    """
    try:
        import uvicorn

        from eaedit.ui.app import create_app
    except ModuleNotFoundError as exc:
        if (exc.name or "").split(".")[0] not in ("uvicorn", "fastapi", "starlette", "sse_starlette"):
            raise
        raise click.ClickException("the UI needs the ui extra: pip install 'eaidl[ui]'") from None
    serve_mcp = not no_mcp and not review
    if serve_mcp:
        try:
            import mcp.server  # noqa: F401
        except ModuleNotFoundError as exc:
            if (exc.name or "").split(".")[0] != "mcp":
                raise
            raise click.ClickException(
                "the MCP endpoint needs the ui extra: pip install 'eaidl[ui]' (or serve with --no-mcp)"
            ) from None
    import os
    import secrets

    from eaedit.mcp.models import Models
    from eaedit.mcp.workspace import Config

    models = Models(author)
    models.add(
        Config(
            model=Path(model),
            catalogues=[Path(c) for c in catalogues],
            idl_configs=[Path(c) for c in idl_configs],
            author=author,
        ),
        default=True,
    )
    if review:
        with _errors():
            opened = models.get(None).open_review(Path(review))
        click.echo(f"review-only session of {models.get(None).review.changes}: {opened.message}")
    token = os.environ.get("EAEDIT_UI_TOKEN") or secrets.token_urlsafe(16)
    review_token = os.environ.get("EAEDIT_UI_REVIEW_TOKEN") or secrets.token_urlsafe(16)
    if review_token == token:
        raise click.ClickException("EAEDIT_UI_REVIEW_TOKEN must differ from EAEDIT_UI_TOKEN")
    shown = url_host or ("localhost" if host in ("0.0.0.0", "::") else host)
    if ":" in shown and not shown.startswith("["):
        shown = f"[{shown}]"  # an IPv6 literal in a URL
    click.echo(f"http://{shown}:{port}/?token={token}" + (" (read-only)" if review else ""))
    if not review:  # with --review the one link is read-only already
        click.echo(f"review link (read-only): http://{shown}:{port}/?token={review_token}")
    if serve_mcp:
        click.echo(f"MCP (streamable HTTP): http://{shown}:{port}/mcp  (Authorization: Bearer {token})")
    if _loopback(host):
        click.echo("  only reachable from this machine; serve with --host 0.0.0.0 to share it")
    else:
        click.echo("  reachable from other machines that can reach this one")
        if url_host is None and host in ("0.0.0.0", "::"):
            click.echo(
                "  the link names localhost: add --url-host <name> (this machine's name or address) for one colleagues can open"
            )
    try:
        app = create_app(
            models, token, review_token=review_token, review_only=bool(review), mcp=serve_mcp, hosts=[host, url_host]
        )
    except ValueError as exc:
        raise click.ClickException(f"EAEDIT_UI_REVIEW_TOKEN: {exc}") from None
    uvicorn.run(app, host=host, port=port, log_level="warning")


def _loopback(host: str) -> bool:
    """Whether ``host`` (an address or name to listen on) is reachable from this machine only."""
    import ipaddress

    if host.strip("[]").lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False
