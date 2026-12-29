#!/usr/bin/env python3
"""Install, verify and remove the skills of this repository (Python 3.9+, standard library only; works on Windows,
macOS and Linux).

The repository keeps skills nested under top-level category folders (`<category>/<skill>/`, `<category>/<sub>/<skill>/`,
e.g. `design/<skill>/`, `design/game/<skill>/`). Agent tools scan one level (`<skills dir>/<name>/SKILL.md`), so this
script flattens them: every skill is copied to a folder named after the skill.

Subcommands
  list                    show the skills in this repository and their groups
  user                    install into the user level: ~/.agents/skills/<name>/  (override with --target)
  project PATH            pin a copy into PATH/.agents/skills/<name>/ and write PATH/.agents/skills.lock.json
  verify                  list installed skills, check front-matter name == folder name and lock hashes
  uninstall               remove installed skills (only ones this tool put there, unless --force)

Harnesses: every harness this installer can target is an entry of `scripts/harnesses.json` (the registry: skills
folders, instruction file, import syntax, size caps, minimum version, sources); a harness is added by adding an entry,
not by changing this script. `--agent ID[,ID...]|all` (install and uninstall; default: the registry's primary harness,
omp, so nothing changes for existing users) chooses which harness folders receive a copy. A harness's skills folder is
`<project>/<skills.project>` or, at user level, `<skills.user>` (override with `--target` for the primary harness and
`--<id>-target` for any other). A harness whose entry says `skills.shared_with` uses that harness's folders and option
(Codex reads `.agents/skills`, omp's): one copy, a lock record for each, and `uninstall --agent` for one of them keeps
the files while another's record needs them. Every copy of a skill is identical. The one lock (`.agents/skills.lock.json`, next to the
primary folder at user level) records each copy under `skills.<name>.targets.<id>` as `dest` and `sha256`; an entry
installed for the primary harness only has no `targets` key, exactly as before. The lock also records which registry
it was written from (`registry`: version and sha256) and the facts of every harness it records a copy for
(`harnesses`), so project-side scripts never read this repository. A recorded target is refreshed by every later install
of that skill, `verify` checks every recorded copy, and `uninstall` removes every recorded copy (or one harness's with
--agent) when it is unedited. A lock written before the registry existed (no `harnesses`, v0.4.0 or v0.5.x) is read as
before.

Vendored files: a skill may ship files the using project must hold itself (scripts its hooks call), listed in the skill's
`vendor.json` (`{"files": ["scripts/x.py", ...]}`; the Agent Skills front matter has no field for it). `project` copies
them, flat, into one folder per skill that the project names (`--vendor-dest SKILL=FOLDER`, kept in the lock), and records
each file's hash per skill in the lock. An update overwrites and deletes only files the previous lock entry lists. A file
already at the destination that the lock does not list is never overwritten: the install fails and names it, and
`--adopt` takes over the files named in vendor.json once. `verify --project` fails on a missing, edited or extra copy.

Selection: --select takes names or groups: `all` (default), a group folder such as `design` (skills directly in it)
or `design/game`, or skill names; several values may be given. Use --dry-run to print what would happen
without writing anything.

Exit status: 0 success, 1 conflict or verification failure, 2 precondition or usage error.
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

# The installer package lies next to this file. Python run with -I or -P leaves this folder off sys.path.
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from installer.cmd_install import cmd_install
from installer.cmd_uninstall import cmd_uninstall
from installer.cmd_verify import cmd_verify
from installer.folders import folder_owner, target_option
from installer.registry import facts, harness_ids, parse_agents, primary_id
from installer.source import discover


def cmd_list(_: argparse.Namespace) -> int:
    for s in discover():
        print(f"{s.group:<12} {s.name}")
    return 0


def agent_arg(text: str) -> str:
    try:
        parse_agents(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None
    return text


def agent_help() -> str:
    ids = harness_ids()
    return (
        f"which harnesses get a copy: one or more of {', '.join(ids)} (comma-separated), or all; default {primary_id()}. "
        "A copy the lock already records for a skill is refreshed whatever this says. Folders and facts: scripts/harnesses.json"
    )


def add_target_options(sp: argparse.ArgumentParser, what: str) -> None:
    """One `--<id>-target DIR` option for every harness but the primary one (its folder is `--target`)."""
    for hid in harness_ids():
        if hid != primary_id() and folder_owner(hid) == hid:
            sp.add_argument(f"--{hid}-target", dest=target_option(hid), metavar="DIR", help=f"{facts(hid)['name']} skills folder {what} (default {facts(hid)['skills']['user']})")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=(__doc__ or "").split("\n\n")[0],
        epilog="Exit status: 0 success, 1 conflict or verification failure, 2 precondition or usage error. "
        "Full procedure: INSTALL.md at the repository root.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp: argparse.ArgumentParser, with_select: bool = True) -> None:
        if with_select:
            sp.add_argument("--select", nargs="+", metavar="SEL", help="all (default), design, design/game, or skill names")
        sp.add_argument("--dry-run", action="store_true", help="print what would happen; write nothing")

    sub.add_parser("list", help="list the skills in this repository").set_defaults(func=cmd_list)

    u = sub.add_parser("user", help="install into ~/.agents/skills/<name>/")
    common(u)
    u.add_argument("--target", metavar="DIR", help=f"skills folder of the primary harness to install into (default {facts(primary_id())['skills']['user']})")
    add_target_options(u, "to install into")
    u.add_argument("--agent", type=agent_arg, help=agent_help())
    u.add_argument("--force", action="store_true", help="replace existing folders whose content differs")
    u.add_argument("--allow-uncommitted", action="store_true", help=argparse.SUPPRESS)
    u.set_defaults(func=lambda a: cmd_install(a, "user"))

    pr = sub.add_parser("project", help="pin a copy into <project>/<each harness's skills folder> (default .agents/skills) and write skills.lock.json")
    pr.add_argument("path", help="project root")
    common(pr)
    pr.add_argument("--agent", type=agent_arg, help=agent_help())
    pr.add_argument("--force", action="store_true", help="replace existing folders whose content differs")
    pr.add_argument("--allow-uncommitted", action="store_true", help="pin even if this repository has no commit or uncommitted skill changes (lock is then not reproducible)")
    pr.add_argument("--vendor-dest", action="append", metavar="SKILL=FOLDER", help="folder (relative to the project, no `..`) that receives the files the skill lists in vendor.json; repeatable; kept in the lock, so an update needs it only the first time")
    pr.add_argument("--adopt", action="store_true", help="take over files already in a vendor folder that the lock does not list, when their names match vendor.json; they are replaced by the pinned version and the output says which differed")
    pr.add_argument("--scaffold-adapters", action="store_true", help="create missing .agents/adapters/<skill>/adapter.md from each skill's template and print AGENTS.md lines")
    pr.set_defaults(func=lambda a: cmd_install(a, "project"))

    v = sub.add_parser("verify", help="list installed skills; check name == folder and lock hashes")
    v.add_argument("--project", metavar="PATH", help="verify the skills pinned in PATH instead of the user level")
    v.add_argument("--target", metavar="DIR", help=f"skills folder of the primary harness to verify (default {facts(primary_id())['skills']['user']})")
    add_target_options(v, "the user-level skills were installed to")
    v.add_argument("--select", nargs="+", metavar="SEL", default=None, help="skills that must be installed (default: no presence requirement beyond the lock)")
    v.add_argument("--against-source", action="store_true", help="warn when an installed skill differs from this repository's current copy")
    v.set_defaults(func=cmd_verify)

    x = sub.add_parser("uninstall", help="remove installed skills")
    x.add_argument("--project", metavar="PATH", help="uninstall from the skills pinned in PATH instead of the user level")
    x.add_argument("--target", metavar="DIR", help=f"skills folder of the primary harness to remove from (default {facts(primary_id())['skills']['user']})")
    add_target_options(x, "for a user-level skill the lock does not record")
    x.add_argument("--agent", type=agent_arg, help=f"remove only these harnesses' copies (default: every copy the lock records, or the {primary_id()} copy of a skill it does not list)")
    x.add_argument("--select", nargs="+", metavar="SEL", default=None, help="skills to remove (default: every skill of this repository that is installed)")
    x.add_argument("--dry-run", action="store_true", help="print what would be removed")
    x.add_argument("--force", action="store_true", help="also remove folders that were modified or not installed by this tool")
    x.set_defaults(func=cmd_uninstall)
    return p


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
