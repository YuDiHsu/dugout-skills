# Adapter: posting-issues-and-prs

Copy to `.agents/adapters/posting-issues-and-prs/adapter.md` in the project and fill every line. Platform sections first, then one section per target repository. Add a section the first time a new platform or repository is used.

## Platform: `<Gitea | GitHub | GitLab | other>`
- Credentials: `<environment variable names or the CLI's login; never values>`.
- List titles: `<API call or CLI command, issues and PR/MRs, all states>`.
- List labels: `<repository and organisation level>`.
- Apply labels: `<call or command; note whether it takes ids or names>`; read back with `<call or command>`.
- Create a label: `<call or command; fields name, colour, description>`.
- Change a title: `<call or command>`.

## Repository: `<owner>/<repo>`
- Platform and host: `<platform, host>`.
- Summary language: `<language>`.
- Team label: `from:<team>`; scope used for items addressed to the owning team: `<scope>`.
- Kind labels in use: `<kind:todo, kind:contract, ...>`.
- Existing conventions to match: `<example titles, templates, contribution guide>`.
