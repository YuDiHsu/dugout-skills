"""The rules of the danger reviewer (scripts/danger_classify.py), one module per kind of rule.

Projects import the public names from danger_classify.py, never from here. Layers, lowest first: core and pyview
(no imports from the package), away (what a judge may decide while the owner is away), adapter, shell, the rule modules (kube, git, fs, data, unknown, grants, log),
commands (which program a call starts), judge, classify; then the harness hooks (harness, which claude and codex share).
"""
