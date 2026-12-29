"""Which folders a command works on: the project, each harness's skills folder, the lock file, and the folders a lock or an
option may name (never one outside the project, or another than the command was told to use)."""

from __future__ import annotations

import argparse
from pathlib import Path

from .core import LOCK_FOLDER, LOCK_NAME, fail
from .files import lexical, safe_rel, same_path
from .registry import facts, harness_ids, primary_id, project_dest, user_default


def project_of(args: argparse.Namespace) -> Path | None:
    """The project root when the command works on a project (`project PATH`, `--project PATH`), else None (user level)."""
    given = getattr(args, "path", None)
    if given is None:
        given = getattr(args, "project", None)
    if given is None:
        return None
    project = Path(given).expanduser().resolve()
    if not project.is_dir():
        fail(f"project folder {project} does not exist")
    return project


def folder_owner(agent: str) -> str:
    """The harness whose skills folders `agent` uses: itself, or the one its `skills.shared_with` names."""
    return facts(agent)["skills"].get("shared_with", agent)


def target_option(agent: str) -> str:
    """The Namespace attribute of a harness's user-level folder option (`--<id>-target`); the primary one is `target`,
    and a harness that shares another's folders takes that one's option."""
    agent = folder_owner(agent)
    return "target" if agent == primary_id() else f"{agent.replace('-', '_')}_target"


def agent_folder(args: argparse.Namespace, agent: str) -> Path:
    """The skills folder of a harness: <project>/<its project folder>, or at user level the folder given with `--target`
    (primary harness) or `--<id>-target`, else the registry's user folder."""
    project = project_of(args)
    if project is not None:
        return project / project_dest(agent)
    given = getattr(args, target_option(agent), None)
    return Path(given).expanduser().resolve() if given else user_default(agent)


def agent_folders(args: argparse.Namespace) -> dict[str, Path]:
    return {a: agent_folder(args, a) for a in harness_ids()}


def resolve_dirs(args: argparse.Namespace) -> tuple[Path, Path]:
    """Return (the primary harness's skills dir, lock file) for user/project/verify/uninstall."""
    primary = agent_folder(args, primary_id())
    project = project_of(args)
    return primary, (project / LOCK_FOLDER / LOCK_NAME if project is not None else primary.parent / LOCK_NAME)


def user_dest(folder: Path) -> str:
    """How the user-level lock names a skills folder: `~/...` below the home folder, else the absolute path."""
    try:
        return "~/" + folder.resolve().relative_to(Path.home().resolve()).as_posix()
    except ValueError:
        return folder.resolve().as_posix()


def default_dest(agent: str, folder: Path, project: Path | None) -> str:
    """The lock text of a folder this command chose itself. In a project it is the registry's folder of the harness,
    written without looking at the disk, so a skills folder that is a junction or link to a shared folder (a v0.4.0
    layout) is named the way it always was."""
    return project_dest(agent) if project is not None else user_dest(folder)


def project_folder(project: Path, dest: object, what: str) -> Path:
    """A folder inside the project; ValueError when it escapes the project (also through a symlink)."""
    rel = safe_rel(dest, what)
    folder = project / rel
    try:
        folder.resolve().relative_to(project.resolve())
    except ValueError:
        raise ValueError(f"{what} {dest!r} resolves outside the project {project}") from None
    return folder


def vendor_folder(project: Path, dest: str) -> Path:
    """The vendor destination folder inside the project."""
    return project_folder(project, dest, "vendor destination")


def target_folder(project: Path, agent: str, dest: object, what: str) -> Path:
    """The folder of a project-level target. The default folder of a harness whose registry entry says `link_allowed`
    (omp's `.agents/skills`: a link to a shared folder there has always worked) is taken as written; every other
    destination, every other harness's folder included, must stay inside the project once links are resolved
    (ValueError)."""
    if facts(agent)["skills"]["link_allowed"] and isinstance(dest, str) and same_path(safe_rel(dest, what), project_dest(agent)):
        return project / project_dest(agent)
    return project_folder(project, dest, what)


def user_target_folder(agent: str, dest: object, expected: Path | None) -> Path:
    """The folder of a user-level target: written as `~/...` or an absolute local path, never relative, rooted without
    a drive, a `~user` form or a network path, and equal to the folder this command was told to use (the default or the
    one given with --target for the primary harness, --<id>-target for another). ValueError otherwise."""
    if not isinstance(dest, str) or not dest.strip():
        raise ValueError(f"lock target {agent!r}: expected a non-empty destination")
    text = dest.strip()
    if text.replace("\\", "/").startswith("//"):
        raise ValueError(f"lock target {agent!r} destination {dest!r} is a network path")
    if text.startswith("~"):
        if not text.replace("\\", "/").startswith("~/"):
            raise ValueError(f"lock target {agent!r} destination {dest!r}: only `~/...` is accepted, not another user's folder")
        folder = Path(text).expanduser()
    else:
        folder = Path(text)
    if not folder.is_absolute() or ".." in folder.parts:
        raise ValueError(f"lock target {agent!r} destination {dest!r} must be `~/...` or an absolute local path without `..`")
    if expected is not None and lexical(folder) != lexical(expected):
        option = "--" + target_option(agent).replace("_", "-")
        raise ValueError(
            f"lock target {agent!r} destination {dest!r} is not the folder this command uses ({expected}); "
            f"pass {option} with the folder the skills were installed to, or edit the lock by hand"
        )
    return folder
