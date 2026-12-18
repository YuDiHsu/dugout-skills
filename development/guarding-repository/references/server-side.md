# Server-side protection

Hooks run on the committer's machine and can be skipped; what must hold for everyone is set on the hosting platform. Setting it is the owner's decision (SKILL.md Steps 8); this page is what to propose and how to check it.

## Branch protection
- Protect the default branch: no direct push, no force-push, no deletion; changes arrive by pull or merge request.
- Required status checks only when a CI or a check that reports commit statuses exists; otherwise there is nothing to require.
- Required approvals only when more than one person reviews. A single-owner repository gains nothing from them and the owner cannot approve their own requests.

## CODEOWNERS
Use it only when more than one person or team must approve, and different paths belong to different people. Then turn on the protection option that requires a code owner's approval; the file alone only requests reviewers.

The syntax depends on the platform and its version. Check it before writing the file; do not reuse another platform's file unchanged.

| Platform | Pattern | Several matching lines |
| :-- | :-- | :-- |
| GitHub | gitignore-style patterns (`*`, `/docs/`, `**/logs`); `!` and `[ ]` do not work | The last matching line wins |
| Gitea 28.4 | A regular expression per line, anchored at both ends after a leading `/` is removed (`.*`, `docs/.*`; a literal dot is `\\.`). `*` and `/docs/` match no file. Later versions also accept a pattern that starts with `*` or contains `/*` as a glob | Every matching line needs an approval; a line whose only owner is the author is waived |

Other platforms (GitLab and others) have their own syntax; read their documentation for the version in use.

## Check it
- A line with invalid syntax is skipped without failing the push, so a wrong file looks like a working one. After the first file and after each change, open a test pull request that touches one owned path and read back the requested reviewers; or read the platform's list of CODEOWNERS errors where it has one (GitHub shows them on the file and through its API).
- Give the CODEOWNERS file itself an owner, so the rules cannot be changed without that owner's review.
- Record in the adapter which protection exists and where (`Server-side protection in place`).
