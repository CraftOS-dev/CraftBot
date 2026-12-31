> [!IMPORTANT]
> **Note for contributors:** When branching out, create a new branch from the `dev` branch.

# 🚀 Welcome to **CraftBot**! 

You are seeing this probably because you want to contribute to our project, and we welcome you!
To ensure contributor feels welcome, we have this guide to help you get started and ensure your contributions can be efficiently integrated into the project.

## 🌟 Links

- [Discord Community](https://discord.gg/ZN9YHc37HG)  
- [Issue Tracker](https://github.com/CraftOS-dev/CraftBot/issues)

## 1. 🚀 Ways to Contribute

Here are all the things you to contribute to the community.

- 📝 Submitting bug reports or feature requests
- 💡 Improving documentation
- 🔍 Perform tests and fixing bugs
- 🛠️ Contributing code
- 🌐 Helping other users

## 📫 There are several ways to collaborate with the team and community:

### GitHub Collaboration
- [Open an issue](https://github.com/CraftOS-dev/CraftBot/issues) for bug reports, feature requests, or discussions
- Submit pull requests to contribute code or documentation
- Join ongoing discussions in existing issues and PRs

### Community Channels
- Join our [Discord community](https://discord.gg/ZN9YHc37HG) for real-time discussions
- Join our voice channel for direct communication.
- Participate in community events (if we have any).
- Get help from other community members

### Direct Contact
- Email: thamyikfoong@craftos.net
- For business inquiries or sensitive matters, please reach out directory via email
- For general questions, prefer public channels like GitHub issues or Discord

For faster responses, consider using our Discord channel where the whole community can help!

## 2. 🛠️ Development Setup

### Fork and Clone

1. Fork the [**CraftBot**](https://github.com/CraftOS-dev/CraftBot) repository
2. Clone your fork:
```shell
git clone https://github.com/<your-github-username>/CraftBot.git
cd CraftBot
```

### Install and Run

Any Python 3.8 or newer works. CraftBot downloads its own private Python 3.10 and Node.js 24, so you do not need to install Node.js (see [Getting Started](README.md#-getting-started) for details and troubleshooting).

```shell
python craftbot.py install    # Windows; use python3 on macOS and Linux
python craftbot.py logs       # Show the last log lines if something fails
```

To work on CraftBot, stop the background service and run it in the foreground instead:

```shell
python craftbot.py stop
python run.py                 # Browser UI (production build, rebuilt when sources change)
python run.py --dev-ui        # Browser UI through the Vite dev server, with hot reload
python run.py --cli           # Terminal UI
```

In a source checkout, CraftBot keeps its state (settings, agent files, memory, logs) inside the repository folder. Set `CRAFTBOT_HOME` to a different folder to run against separate, clean state.

---

# 📋 Workflow SOPs

Keep it simple. The point is shared rhythm, not bureaucracy.

## 3. 🌿 Branches

- Base off `dev`, never `main` or `staging`.
- Name: `type/short-description` — kebab-case.
  - Types: `feat`, `fix`, `chore`, `refactor`, `docs`, `hotfix`
  - Examples: `feat/discord-role-sync`, `fix/webhook-retry-loop`
- One branch = one focused change. If it grows past ~400 lines or two days of work, split it.
- Delete the branch after merge.

Flow: `dev` → `staging` → `main`. Never push directly to `staging` or `main`.

Create a new branch for your work:
```shell
git checkout -b feat/your-feature-name
```

To help fix a bug:
```shell
git checkout -b fix/bug-name
```

## 4. ✅ Commits

**Format:**
```
<type> <issue number if exists eg: #245>: <short summary in imperative mood>

<optional body — why, not what>
```

- Types: `feat`, `fix`, `chore`, `refactor`, `docs`, `test`, `style`
- Summary ≤ 72 chars, no period, imperative ("add" not "added").
- Body explains **why** the change was needed if it's not obvious. The diff shows *what*.
- Commit often, but each commit should pass lint/build on its own.

**Good:**
- `fix: prevent duplicate role assignment on rejoin`
- `feat: add /ban-history slash command`

**Bad:**
- `update stuff`
- `WIP`
- `fixed the thing John mentioned`

Before committing, run lint — see [section 5](#5--linting). Then:
```shell
git add .
git commit -s -m "feat: your descriptive message"
git push origin your-branch-name
```

## 5. 🧹 Linting

CraftBot uses [**ruff**](https://docs.astral.sh/ruff/) for both formatting and linting. The same checks run in CI on the `staging` branch (see [`.github/workflows/staging-lint.yml`](.github/workflows/staging-lint.yml)).

Install if you don't have it:
```shell
pip install ruff
```

**Run before every commit:**
```shell
ruff format .         # auto-format your code
ruff check .          # lint
```

**Auto-fix what ruff can fix:**
```shell
ruff check . --fix
```

**CI smoke test** (catches broken imports and syntax errors that ruff misses):
```shell
python -m compileall -q app agent_core agents decorators skills
```

### Common errors and how to fix them

| Code  | What it means                          | Fix                                                                 |
|-------|----------------------------------------|---------------------------------------------------------------------|
| F401  | Unused import                          | Delete it. If it's an `__init__.py` re-export, add to `__all__`.    |
| F841  | Unused local variable                  | Delete it. If it's the return of a side-effecting call, drop the LHS (`foo()` instead of `x = foo()`). |
| F821  | Undefined name                         | **Real bug.** Missing import or typo.                               |
| F402  | Import shadowed by loop variable       | **Real bug.** Rename the loop variable.                             |
| E402  | Import not at top of file              | Move it up. If ordering is load-bearing (sys.path setup, logging suppression, asyncio shims), add the file to `[lint.per-file-ignores]` in [`.ruff.toml`](.ruff.toml). |
| E712  | `== True` / `== False` comparison      | Use `if x:` / `if not x:`. For SQLAlchemy filters use `.is_(True)`. |
| E722  | Bare `except:`                         | Replace with `except Exception:` (still catches everything you want, lets `KeyboardInterrupt`/`SystemExit` propagate). |
| E741  | Ambiguous variable name (`l`, `I`, `O`)| Rename — e.g. `l` → `line`, `label`, `loop`, depending on context.  |

### About `.ruff.toml`

The repo ships a [`.ruff.toml`](.ruff.toml) that:
- **Excludes** `app/data/agent_app_template/` — that directory contains Jinja templates with `{{placeholders}}`, not valid Python.
- **Ignores E402 per-file** for a small set of files (logging setup, asyncio shims, registry init) where import ordering is deliberate.

**Do not** add new entries casually. If you hit E402 in a new file, prefer moving the import; only add the file to the ignore list if the ordering is genuinely load-bearing, and explain why in your commit.

## 6. 🔀 Pull Requests

**Title:** same format as a commit (`feat: …`, `fix: …`). Keep under ~70 chars.

**Description template:**
```markdown
## What
1-3 bullets on what changed.

## Why
The problem this solves or the goal. Link the issue: Closes #123

## How to test
Steps to verify locally. Include any env vars, seed data, or commands.

## Screenshots / Logs
If UI or behavior changed.
```

**Rules:**
- Open as **Draft** until it's ready for review.
- Keep PRs small — under ~400 lines of diff where possible. Big PRs get stale and miss bugs.
- Self-review your own diff before requesting review. Catch the obvious stuff first.
- At least 1 approval before merge. No self-merging on shared branches.
- Squash-merge into `dev` (keeps history clean). Merge-commit into `staging`/`main`.
- Resolve all conversations before merging.
- If CI is red, fix it — don't merge around it.

**Open a PR:**
- Go to the [**CraftBot** repository](https://github.com/CraftOS-dev/CraftBot)
- Click "Compare & Pull Request" and open a PR against `dev`
- Fill in the PR template with details about your changes

## 7. 🐛 Issues

**Bug template:**
```markdown
**What happened:**
**What I expected:**
**Steps to reproduce:**
1.
2.
**Environment:** (browser, OS, server, version/commit)
**Logs / screenshots:**
```

**Feature template:**
```markdown
**Problem:** What user pain are we solving?
**Proposal:** What should it do?
**Out of scope:** What we're *not* doing.
**Acceptance:** How we know it's done.
```

**Labels (use at least one):**
- `bug`, `feature`, `chore`, `docs`
- Priority: `p0` (drop everything), `p1` (this sprint), `p2` (soon), `p3` (whenever)
- `blocked`, `needs-info`, `good-first-issue`

**Rules:**
- Search before opening — avoid duplicates.
- One problem per issue. Split if it's two things.
- Assign yourself when you start working on it.
- Close with the PR (use `Closes #123` in the PR body).

---

## 8. 🤝 Community Guidelines

- Be respectful and inclusive
- Help others learn and grow
- Provide constructive feedback
- Ask questions when unsure
- Enjoy building agents

## 9. 📫 To Get Help

- Open an [issue](https://github.com/CraftOS-dev/CraftBot)
- Join our Discord community

Thank you for contributing to **CraftBot**! 🌟
