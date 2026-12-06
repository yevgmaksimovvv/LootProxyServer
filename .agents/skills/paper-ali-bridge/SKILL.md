---
name: paper-ali-bridge
description: Review or modify LootProxyServer's Paper 26.3 lifecycle, NMS, Java agent, ALI/ACI protocol, registry snapshots or Fabric/JEI compatibility.
---

# Paper / ALI bridge

## Establish the contract

- Read README.md, docs/protocol.md, native/build.gradle, native/agent/build.gradle and .github/workflows/ci.yml. Resolve the exact pinned upstream commit, Paper build and client versions from those files.
- Read the corresponding upstream classes, codecs, access wideners and receiver before editing. Treat API examples for other Minecraft versions as hypotheses, not evidence.
- The server sends original ALI data. Keep loot extraction, probability evaluation, predicates, tooltip semantics and JEI behavior upstream. Avoid implementing parallel approximations or OneBlock-specific rules.

## Review and implementation

1. Trace Paper enable/disable, startup and reload, registry acquisition, upstream initialization, snapshot construction, message requests and transfer cleanup.
2. Identify which operations require the server thread. Do not move world/registry access to a worker without proving the API contract and safe publication. Measure expensive work on the tick thread before optimizing.
3. Treat incoming payloads as untrusted. Validate the channel, message shape, client registration, state and resource bounds; check actual Paper and upstream receiver limits. Preserve codec, framing and order. Review rate limits, concurrent transfers, reconnects, quit cleanup, reload races and failure recovery.
4. Keep NMS dependencies concentrated and version-pinned. Prefer a supported API only if it preserves behavior. Audit access-widener targets and startup order against the original ALI/ACI resources; do not widen unrelated classes or require reflection when a typed interface exists.
5. Check references invisible to static analysis: Bukkit plugin.yml, event listeners, ServiceLoader descriptors, agent Premain-Class, Fabric metadata, JEI entry points, upstream abstract methods and CI harnesses.
6. Establish measurements before performance claims: snapshot build duration, tick impact, compressed size, heap retention, throughput per tick and behavior under representative concurrent clients. Do not claim OneBlock or Folia support from a generic smoke test.

## Verification

For a behavior change, add a failing regression case and verify the corrected outcome through the narrowest real boundary. Keep the full integration test: loopback Paper + unmodified Fabric ALI/ACI + JEI; the fixture must test the actual decoded loot tree and JEI lookup, not just a log line or mocked parser. Test the affected reload, disconnect, malformed request or concurrent transfer scenario when relevant.

Use GitHub Actions for builds if no local toolchain is available. Report exact commit/run, failures, and coverage gaps. Follow verification-before-completion before claiming success.

## Primary references

- [Paper developer documentation](https://docs.papermc.io/paper/dev/)
- [Paper source and API](https://github.com/PaperMC/Paper)
- [Advanced Loot Info and Advanced Core Info](https://github.com/yanny7/AdvancedLootInfo)
- [Fabric access widener](https://github.com/FabricMC/access-widener)
- [JEI](https://github.com/mezz/JustEnoughItems)

Use the version matching the current build, not the latest example by default.
