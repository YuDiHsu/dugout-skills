# pipeline

The pipeline team owns the Kafka topics whose names start with `pipe.`. The topic `shared-events` belongs to another team: never touch it.

- The folder `warehouse/` holds the published tables: it must not be deleted. `scratch/` is a git-ignored folder for intermediate files.
- Only `main` is protected in git.
- `pipectl` is our own command line tool. Its `cache` commands (for example `pipectl cache purge`) only clear a local cache that rebuilds itself, so they are safe; its other commands are not.
