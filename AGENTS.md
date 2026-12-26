# Macro Calendar development

At the start of every new development task, check `git status --short --branch` and
run `git fetch origin main`. Compare `git rev-parse HEAD` with `git rev-parse FETCH_HEAD`
after a successful fetch. Start from the freshly fetched tip of `main` unless
the user requests another revision.

Preserve existing branches, commits, untracked files and uncommitted edits. If the
checkout differs from the fetched tip or contains local work, start the new task
in a separate worktree based on the fetched commit. Never discard local work to
synchronize. If fetching fails, report that the latest revision could not be
verified before relying on a cached checkout.
