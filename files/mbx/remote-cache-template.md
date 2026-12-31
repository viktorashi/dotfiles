# Turn on mbx remote caching (GitHub Actions cache) for a Rust project

1. `mise.toml` (keep your Rust version, just add the option), then `mise install && mise lock`:

```toml
[tools]
rust = { version = "stable", mr_boxington = true }
mr-boxington = "2.6.1"
```

2. `.github/workflows/ci.yml`:

```yaml
name: ci
on:
  pull_request:
    branches: [main]
  push: # a merged PR is a push: this is what fills the shared cache
    branches: [main]

permissions:
  contents: read

jobs:
  ci:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v7
      - uses: jdx/mise-action@v5
      - uses: jdx/mr-boxington-action@fa2438baea736deb5fc7c78eb80d1d1625f34bed # v1
        with:
          save-on-pull-request: "true" # else PRs only read
          cache-generation: ${{ github.job }} # one cache per job
          # Several Cargo workspaces (or CARGO_TARGET_DIR)? Also add:
          # github-cache-mode: objects
      - run: mise x -- cargo test --locked
```

A PR's cache is readable only by that PR; main's is readable by everyone. GitHub
keeps 10 GB per repository and evicts the least recently used.

Docs: https://mr-boxington.jdx.dev/github-action
