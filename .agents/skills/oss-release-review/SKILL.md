---
name: oss-release-review
description: Audit LootProxyServer's distributed binaries, embedded upstream code, direct and transitive dependencies, copyright notices, licenses and release artifacts.
---

# OSS release review

Scope: publicly distributed Paper plugin and JVM agent, upstream Fabric ALI/ACI JARs, and this repository's source. Build-only and test-only dependencies have a different distribution relationship; distinguish them explicitly.

1. Pin the source commit and exact artifacts. Inspect Gradle manifests, dependency resolution, upstream revisions, shadow/relocation rules, bundled classes/resources, and CI packaging. Generate or inspect a resolved dependency inventory (SBOM when available). Distinguish embedded, redistributed, runtime-provided, build-only and test-only dependencies.
2. For every redistributed or embedded component, obtain its actual license and copyright/NOTICE at the distributed version. Do not infer the license from the package name or a repository badge. Inspect conflicts, transitive content, dual-license choices, copied resources and modified files. Unknown licenses remain unresolved.
3. Map license obligations to binary/source redistribution and the actual linking relationship. Check preservation of notices, license texts, required modification notices, source availability or offer obligations, patent terms and trademark restrictions. For contested copyleft or legal interpretation, record uncertainty and escalate to qualified legal review rather than inventing clearance.
4. Inspect the built JARs and release assets, including nested or shaded classes. Verify the original ALI/ACI and other required notices are actually present, not merely mentioned in README or Gradle. Check that Minecraft/Paper implementation code and test-only artifacts were not unintentionally bundled. Confirm upstream attribution, independent product branding and checksums.
5. Check that the release target is the verified commit, artifacts came from successful CI, and no credentials, personal data or proprietary assets are included. Never print secrets into logs or review output.

## Report

Provide a compact inventory: component, exact version/revision, distribution relationship, license evidence, obligation, compliance evidence, and unresolved action. Distinguish verified artifact contents from source-only assumptions. Block a positive clearance claim on missing evidence or unresolved obligations. A technical license inventory is not legal advice or a guarantee against claims.

## Primary references

- [OSI license texts](https://opensource.org/licenses)
- [SPDX license list](https://spdx.org/licenses/)
- [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0)
- [Minecraft EULA](https://www.minecraft.net/en-us/eula)
- [Minecraft Usage Guidelines](https://www.minecraft.net/en-us/usage-guidelines)
- Actual upstream license files at the commits and versions being distributed.
