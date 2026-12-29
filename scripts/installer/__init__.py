"""The installer (scripts/install.py), one module per responsibility.

People and scripts run install.py, never a module of this package. Layers, lowest first; a module imports only from
the ones before it in this list: core (constants, messages), files (hashes, path checks, removal), source (the clone:
skills and git), registry (harness facts), folders (which folders a command works on), lock (the lock file), vendor
(files a project holds itself), then the commands cmd_install, cmd_verify and cmd_uninstall, which do not import each
other. `list` and the command line itself are in install.py.
"""
