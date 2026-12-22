# Configuration

Each project lives in `~/.hermes/swarm/projects/<name>/`. After changing a file there, run `swarm resume` again: the harness stops when its settings change without you.

| File | Purpose |
|---|---|
| `harness.json` | repo, checks, limits and where work comes from |
| `rules.md` | what bots must know about this project, under 8,000 characters |
| `inbox/` | drop a `.md` file here to ask for something |
| `memory.md` | what the bots have learned; change it with `swarm remember` and `swarm forget` |

## harness.json

| Setting | Meaning |
|---|---|
| `repo`, `main` | path to the clone and its main branch |
| `checks` | commands that must exit 0 on every change |
| `protected` | paths no bot may change |
| `risky` | paths that always get a second check |
| `also_allowed` | paths any item may change, such as a lock file |
| `dependency_check` | audit command, run when dependencies change |
| `auto` | plan and start work without asking |
| `review` | `true`: a person merges. `false`: code merges |
| `merge` | `squash`, `merge` or `rebase` |
| `max_builders` | most items at once for this project |
| `local` | `true` for a repo with a plain git remote and no GitHub. It is merged automatically |
| `security_audit` | weekly audit by the officer |
| `frontend` | browser check and design brief for screens. See [Frontend work](frontend.md) |

## Where work comes from

```json
"sources": [
  {"type": "github", "repo": "you/my-app", "authors": ["you"], "me": "you"},
  {"type": "folder", "path": "~/notes/my-app", "glob": "*.md"},
  {"type": "tickets", "path": "~/tickets", "glob": "*/*.md", "skip_lanes": ["OWNER"]}
]
```

- **github:** open issues written by `authors`. With `me`, issues assigned only to someone else are skipped.
- **folder:** every matching file is one request.
- **tickets:** files with frontmatter `id, repo, lane, priority, phase, depends_on, status`. Only tickets whose dependencies are done are offered. Files are never changed. `swarm tickets <project>` shows what is ready and what blocks the rest.

Editing a request plans it again. Closing it cancels what has not started.

## Several repos in one project

Replace `repo` with `repos`. Each has its own settings, and items can depend on items in another repo.

```json
"repos": {
  "api": {"repo": "~/code/api", "checks": ["make test"], "protected": [".github"], "risky": ["migrations"]},
  "web": {"repo": "~/code/web", "checks": ["pnpm test"], "protected": [".github"], "risky": []}
}
```

## Defaults for new projects

`~/.hermes/swarm/defaults.json` is merged into every project made with `swarm new`, for example `{"review": false}`.

## Updating

`swarm upgrade` fetches the clone you installed from, runs the new version's tests, shows what changed and asks first. `swarm upgrade --back` undoes it. Your projects and results are never touched.
