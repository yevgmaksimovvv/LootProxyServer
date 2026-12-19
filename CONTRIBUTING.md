# Contributing to LootProxyServer

Use [Issues](https://github.com/yevgmaksimovvv/LootProxyServer/issues) for reproducible bugs and feature requests. [Report vulnerabilities privately](SECURITY.md).

Start with a branch from current main. Follow the [pinned build and test commands](README.md#development) and [repository instructions](AGENTS.md). Keep the original ALI evaluator, ACI protocol and Fabric JEI integration.

- Reproduce the problem and add a regression check. Run the Python suite, `python3 scripts/validate_pins.py` and `git diff --check`.
- For Java changes, run the strict bridge build and static checks. For game behavior, run the [Ubuntu integration](README.md#isolated-game-integration-on-ubuntu) against the original client. Document any local gaps and link the corresponding CI results.
- For documentation, run `python3 scripts/check_docs.py`. Use `--external` only from a trusted checkout.
- For agent changes, identify the exact target classes and verify the packaged JARs with the matching agent. For releases, review artifact contents, hashes, licenses and permissions. Keep publication tests offline with mocked GitHub operations.

Open a pull request with the affected issue, tested SHA, evidence, limitations and rollback instructions. Obtain independent review of the final diff, including access rules and any release workflow changes. Wait for [required checks](docs/ci.md) on the proposed merge and verify the resulting main commit. A successful hosted run alone cannot authorize publication.
