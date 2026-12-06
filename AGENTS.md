# Repository instructions

LootProxyServer is a Paper 26.3 bridge for the pinned upstream ALI/ACI engine. The client is upstream Fabric ALI/ACI with JEI. Preserve protocol compatibility; do not introduce a second loot evaluator or client protocol.

## Before changing code

- Read the relevant source, tests, build configuration, and upstream implementation at the pinned revision.
- Define the affected contract, invariants, failure cases and acceptance tests. Make the smallest change that satisfies the task.
- Use the repository skills below by reading their SKILL.md and relevant references. Only load what the task requires.
- For connector-based work, use GitHub repository reads, diffs and Actions as equivalents of local Git and build commands. Do not claim to have used tools or run checks that were unavailable.
- Keep the live server and local machines untouched unless explicitly authorized.

## Skill selection

| Trigger | Skill |
| --- | --- |
| Bug, unexpected behavior or failed CI | [systematic-debugging](.agents/skills/systematic-debugging/SKILL.md) |
| Behavior changes or regression tests | [test-driven-development](.agents/skills/test-driven-development/SKILL.md) |
| Architecture, duplication or refactoring | [codebase-design](.agents/skills/codebase-design/SKILL.md) |
| Suspected unreachable or obsolete code | [prune-dead-code](.agents/skills/prune-dead-code/SKILL.md) |
| Paper, NMS, access widening, ALI/ACI or transport | [paper-ali-bridge](.agents/skills/paper-ali-bridge/SKILL.md) |
| New dependencies, vendored code or release packaging | [oss-release-review](.agents/skills/oss-release-review/SKILL.md) |
| Every completion or merge claim | [verification-before-completion](.agents/skills/verification-before-completion/SKILL.md) |

Use these skills as guidance under the user's request and this file. Never delete existing implementation, tests, branches or uncommitted changes just to enforce a skill's process. Preserve behavioral coverage. For connector-only work, commit candidate changes to a review branch to run CI before merging. Treat third-party scripts and examples as reference material; do not execute them blindly, expose credentials, or send source or secrets to external services.

## Verification

- Use JDK 25, Gradle 9.7.1 and the pinned upstream revision from the current workflow.
- For production changes, build upstream, run the bridge unit tests and the isolated Paper/Fabric/JEI integration test using the commands in README and CI. Do not substitute a mock for the JEI integration.
- Check every relevant Actions job for the exact candidate SHA. Merge only after successful required checks. Verify the resulting main SHA and its checks before reporting a release ready.
- For documentation-only changes, validate changed paths, links, metadata and any applicable CI. No release version bump solely for documentation or skills.
- Report actual results and remaining untested scenarios. Never weaken a test or hide a failure to obtain green CI.

Keep public documentation concise and technical, in English. Skills are development-only; never package them in distributable JARs.
