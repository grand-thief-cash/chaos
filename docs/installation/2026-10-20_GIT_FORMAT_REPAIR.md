# Git and changelog format repair

Reference: `36c3368505dcb7c8bd25f1099c8907f0413e725a` and preceding commits.
Commit messages use a `- vX.Y.Z` header immediately followed by
four-space-indented change bullets, with no blank lines. Each service change carries its own CHANGELOG. Deployment
changes are folded into the corresponding service change rather than left as
standalone deployment commits. Leto0.1.1 is one complete service release.

Original history is retained at `codex/pre-format-20261020`, pointing to
`734a14b9d8ed73d273b169e29e39b9430609a03a`. Per-commit mappings and validation
reports are retained on142 in `logs/git-format-20261020/`.

Production images and sealed artifacts retain their actual original build
revision. The original objects remain reachable; message/changelog cleanup
does not relabel or restart the accepted production services. Runtime source
bytes, release versions, migrations, configuration and secrets remain unchanged.

The spacing correction covers all 113 subsequent commits, preserving service
boundaries and every runtime source byte. The prior formatted history remains
at `codex/pre-spacing-20261020`; spacing and composed revision mappings are in
`logs/git-spacing-20261020/` on142. This correction requires no deployment.

Duplicate unpublished service versions are combined into one commit per
service/version after the shared origin baseline `3593c3c`. Published history
is retained. The scheduler's already-published0.16.0 entry is preserved; its
later cadence changes use0.16.1. Version-group mappings and source-tree checks
are retained in `logs/git-versions-20261020/` on142. The pre-merge history,
including the accepted frontend/runtime artifact revision, stays reachable at
`codex/pre-version-merge-20261020`. Production artifacts retain their actual
original build revision rather than being relabeled after history cleanup.
