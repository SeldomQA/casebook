"""Command-line entrypoints for project setup, review, export, and AI diagnostics."""

from __future__ import annotations

import os
import sys
import webbrowser
from pathlib import Path
from typing import Annotated

import typer
from loguru import logger

from . import __version__


CASEBOOK_BANNER = r"""
   ______                 __                __
  / ____/___ _________   / /_  ____  ____  / /__
 / /   / __ `/ ___/ _ \ / __ \/ __ \/ __ \/ //_/
/ /___/ /_/ (__  )  __// /_/ / /_/ / /_/ / ,<
\____/\__,_/____/\___//_.___/\____/\____/_/|_|
"""

app = typer.Typer(
    help="Render, review, and edit YAML test cases locally.",
    no_args_is_help=True,
    add_completion=False,
)


def configure_logging() -> None:
    """Configure a compact Loguru format for all CLI and HTTP request logs."""
    logger.remove()
    logger.add(
        sys.stderr,
        level="INFO",
        format="<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | <level>{level:<8}</level> | <cyan>casebook</cyan> - <level>{message}</level>",
    )


def version_callback(value: bool) -> None:
    """Handle the eager --version option before Typer validates commands."""
    if value:
        typer.echo(f"casebook {__version__}")
        raise typer.Exit()


def _shorten_banner_value(value: object, max_length: int = 72) -> str:
    """Keep long paths from breaking the startup banner layout."""
    text = str(value or "").strip()
    if len(text) <= max_length:
        return text
    return f"{text[:max_length - 3]}..."


def _serve_banner(
    url: str,
    scan_dirs: list[str],
    files: object,
    cases: object,
    watch: bool,
) -> str:
    """Build the human-friendly server startup banner."""
    rows = [
        ("Version", f"v{__version__}"),
        ("Local UI", url),
        ("Scope", _shorten_banner_value(", ".join(scan_dirs) or ".")),
        ("Loaded", f"{files or 0} files, {cases or 0} cases"),
        ("Watch", "enabled" if watch else "disabled"),
        ("Stop", "Press Ctrl+C"),
    ]
    width = max(len(f"{label}: {value}") for label, value in rows)
    box_width = width + ((width + 1) // 2)
    line = f"+-{'-' * box_width}-+"
    body = "\n".join(
        f"| {label}: {value}{' ' * (box_width - len(f'{label}: {value}'))} |"
        for label, value in rows
    )
    return f"{CASEBOOK_BANNER}\n{line}\n{body}\n{line}"


def _validate_serve_directories(project_root: Path, paths: list[str]) -> list[str]:
    """Normalize and validate every directory before starting the server."""
    from .scanner import normalize_scan_dirs, resolve_project_path

    scan_dirs = normalize_scan_dirs(project_root, paths)
    for scan_dir in scan_dirs:
        try:
            target = resolve_project_path(project_root, scan_dir)
        except ValueError as exc:
            raise ValueError(f"invalid directory: {scan_dir}") from exc
        if not target.exists():
            raise ValueError(f"directory not found: {scan_dir}")
        if not target.is_dir():
            raise ValueError(f"not a directory: {scan_dir}")
    return scan_dirs


@app.callback()
def root(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            help="Show the Casebook version and exit.",
            callback=version_callback,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """Root Typer callback shared by every command."""
    configure_logging()


def serve_project(
    paths: list[str],
    host: str = "127.0.0.1",
    port: int = 8089,
    open_browser: bool = True,
    watch: bool = True,
) -> None:
    """Start the local Casebook web server for the selected YAML paths."""
    from werkzeug.serving import WSGIRequestHandler, make_server

    from .app import create_app

    class LoguruRequestHandler(WSGIRequestHandler):
        """Route Werkzeug access messages through the configured Loguru sink."""

        def log(self, type: str, message: str, *args: object) -> None:
            """Forward request messages without installing a second logging configuration."""
            level = type.upper()
            if level not in {"TRACE", "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"}:
                level = "INFO"
            address = self.address_string().replace("%", "%%")
            logger.log(level, "{} - - [{}] {}", address,
                       self.log_date_time_string(), message % args)

    try:
        project_root = Path.cwd()
    except FileNotFoundError:
        # A shell can retain a deleted directory handle after the path is restored.
        shell_directory = Path(os.environ.get("PWD", ""))
        try:
            if not shell_directory.is_absolute():
                raise FileNotFoundError
            os.chdir(shell_directory)
            project_root = Path.cwd()
        except OSError as exc:
            typer.echo(
                "casebook serve: The working directory is unavailable. Use cd to re-enter the project directory and try again.", err=True)
            raise typer.Exit(1) from exc
    try:
        scan_dirs = _validate_serve_directories(project_root, paths)
    except ValueError as exc:
        typer.echo(f"casebook serve: {exc}", err=True)
        raise typer.Exit(1) from exc
    flask_app = create_app(project_root=project_root,
                           scan_dirs=scan_dirs, watch=watch)
    summary = flask_app.config.get("CASEBOOK_INITIAL_SUMMARY", {})
    url = f"http://{host}:{port}"
    browser_url = f"http://localhost:{port}" if host in {
        "127.0.0.1", "::"} else url
    scan_dirs = summary.get("scan_dirs", scan_dirs)

    typer.echo(_serve_banner(
        url=url,
        scan_dirs=scan_dirs,
        files=summary.get("files", 0),
        cases=summary.get("cases", 0),
        watch=watch,
    ))

    server = make_server(host, port, flask_app, threaded=True,
                         request_handler=LoguruRequestHandler)
    if open_browser:
        webbrowser.open(browser_url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Stopping Casebook")
    finally:
        server.server_close()


@app.command(help="Start the local Casebook web UI.")
def serve(
    paths: Annotated[
        list[str] | None,
        typer.Argument(
            help="YAML case directories relative to the current project root.",
        ),
    ] = None,
    host: Annotated[
        str,
        typer.Option("--host", help="Host to bind."),
    ] = "127.0.0.1",
    port: Annotated[
        int,
        typer.Option("--port", "-p", help="Port to bind."),
    ] = 8089,
    open_browser: Annotated[
        bool,
        typer.Option(
            "--open/--no-open",
            help="Open the web UI in the default browser (enabled by default).",
        ),
    ] = True,
    no_watch: Annotated[
        bool,
        typer.Option("--no-watch", help="Disable filesystem auto-refresh."),
    ] = False,
) -> None:
    """CLI entry point for the local web UI."""
    serve_project(
        paths=paths or [],
        host=host,
        port=port,
        open_browser=open_browser,
        watch=not no_watch,
    )


def initialize_project(project: str, force: bool = False) -> None:
    """Write the scaffold and print next steps for a new project."""
    from .initializer import ProjectInitError, init_project

    try:
        result = init_project(project, force=force)
    except ProjectInitError as exc:
        typer.echo(f"casebook init: {exc}", err=True)
        raise typer.Exit(1) from exc

    typer.echo(f"Initialized Casebook project at {result.project_root}")
    if result.created:
        typer.echo("\nCreated:")
        for path in result.created:
            typer.echo(f"  {path.as_posix()}")
    if result.skipped:
        typer.echo("\nSkipped existing files:")
        for path in result.skipped:
            typer.echo(f"  {path.as_posix()}")
        typer.echo("\nUse --force to overwrite scaffold files.")
    typer.echo("\nNext steps:")
    typer.echo(f"  cd {result.project_root}")
    typer.echo("  casebook serve releases")


@app.command(help="Create a new Casebook test case project.")
def init(
    project: Annotated[
        str,
        typer.Argument(help="Project directory to create or initialize."),
    ],
    force: Annotated[
        bool,
        typer.Option("--force", help="Overwrite existing scaffold files."),
    ] = False,
) -> None:
    """Create or update a Casebook project scaffold."""
    initialize_project(project, force=force)


@app.command(help="Generate an HTML test report from a test run JSON file.")
def report(
    run_file: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            help="Path to a test-runs/*.json file.",
        ),
    ],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o",
                     help="Output HTML path. Defaults to <run-file>.html."),
    ] = None,
    project_root: Annotated[
        Path | None,
        typer.Option(
            "--project-root", help="Project root. Defaults to the parent of test-runs/ or cwd."),
    ] = None,
    language: Annotated[
        str,
        typer.Option("--language", "-l", help="Report language: en or zh-CN."),
    ] = "en",
) -> None:
    """Generate an HTML report from one test run JSON file."""
    from .report import ReportError, generate_report

    try:
        target = generate_report(
            run_file, output_file=output, project_root=project_root, language=language)
    except ReportError as exc:
        typer.echo(f"casebook report: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Generated report: {target}")


@app.command("export", help="Export YAML test cases to a standalone review HTML file.")
def export_cases(
    source: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=True,
            dir_okay=True,
            readable=True,
            help="YAML file or directory to export.",
        ),
    ],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Output HTML path."),
    ] = None,
    tag: Annotated[
        list[str] | None,
        typer.Option(
            "--tag",
            help="Export only cases with this tag. Repeat or use comma-separated values.",
        ),
    ] = None,
    priority: Annotated[
        list[str] | None,
        typer.Option(
            "--priority",
            help="Export only cases with this priority. Repeat or use comma-separated values.",
        ),
    ] = None,
    language: Annotated[
        str,
        typer.Option("--language", "-l", help="Export language: en or zh-CN."),
    ] = "en",
) -> None:
    """Export YAML cases to a standalone review HTML file."""
    from .exporter import ExportError, generate_export

    try:
        target = generate_export(
            source,
            output_file=output,
            tags=tag,
            priorities=priority,
            project_root=Path.cwd(),
            language=language,
        )
    except ExportError as exc:
        typer.echo(f"casebook export: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Exported review HTML: {target}")


@app.command(help="Renumber test case IDs in one YAML file.")
def renumber(
    yaml_file: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            help="YAML test case file to renumber.",
        ),
    ],
) -> None:
    """Renumber case IDs in one YAML file."""
    from .renumber import CaseIdRenumberError, CaseIdRenumberer

    try:
        result = CaseIdRenumberer(Path.cwd()).renumber_file(str(yaml_file))
    except FileNotFoundError:
        typer.echo(f"casebook renumber: file not found: {yaml_file}", err=True)
        raise typer.Exit(1) from None
    except CaseIdRenumberError as exc:
        typer.echo(f"casebook renumber: {exc}", err=True)
        raise typer.Exit(1) from exc

    typer.echo(
        f"Renumbered {result['file_path']}: "
        f"{result['changed']}/{result['total']} IDs changed."
    )
    for item in result["mapping"]:
        if item["changed"]:
            typer.echo(f"  {item['old_id']} -> {item['new_id']}")


ai_app = typer.Typer(help="Local AI integration commands.")
app.add_typer(ai_app, name="ai")


@ai_app.command("tool-call")
def ai_tool_call(
    tool_id: str = "",
    operation_id: str = "",
    input_file: Annotated[Path | None, typer.Option("--input-file")] = None,
    call_id: Annotated[str | None, typer.Option("--call-id")] = None,
) -> None:
    """Invoke the tool authorized for the current diagnostic."""
    import json
    from .ai.bridge import call_registered_operation

    try:
        typer.echo(json.dumps(call_registered_operation(
            tool_id, operation_id, input_file, call_id)))
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@ai_app.command("acknowledge-interruption")
def ai_acknowledge_interruption(job_id: str) -> None:
    """Release a stale diagnostic after checking for orphaned local work."""
    from .ai.api import http_operation
    from .ai.config import SettingsStore
    from .ai.contracts import AIError
    from .ai.diagnostics import Diagnostics

    try:
        Diagnostics(SettingsStore(Path.cwd()),
                    http_operation).acknowledge_interruption(job_id)
    except AIError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo("Diagnostic interruption acknowledged.")


def main(argv: list[str] | None = None) -> None:
    """Run the Typer application, optionally with an explicit argv."""
    app(args=argv)


if __name__ == "__main__":
    main()
