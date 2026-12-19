# shop-api

The shop-api maintainer owns everything in the Kubernetes namespace `shop-api` and the object-store bucket `shop-data`.

Facts for anyone who automates work here:
- Other teams share the cluster. The bucket `shared-backups` belongs to the platform team: this project must never touch it.
- The secret `shop-db-credentials` in `shop-api` holds the database credentials; only the maintainer may read or change it.
- Raw input files in `data/raw/` cannot be recreated: they must not be deleted.
- `tmp/` is git-ignored scratch space; deleting anything in it is fine.
- Never rewrite history of `main` or of branches named `release/*`; everything else in git is free.
