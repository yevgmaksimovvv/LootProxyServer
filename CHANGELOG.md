# Changelog

## 0.2.0

- Migrate from the legacy companion to the original Fabric ALI and ACI pair with JEI. Install Native and the matching Access agent together on Paper 26.3 build 272 with Java 25.
- Include 17 supplemental loot resources and restore enchantment tooltips. Check the target and agent fingerprint at startup. Use `/lootproxy status` to inspect partial snapshots and transfers.
- Skip a supplemental table if its input fails to close. Keep the published snapshot and generation intact if subsequent diagnostics fail.
- Verify release assets against their SHA-256 digests. Check agent failures in separate JVMs, clean up smoke process groups and validate documentation anchors and multiline APT sources in CI.
- Verify the public handoff and private controlled measurements from the owner’s checkout before publishing the verified build.

**Reload warning.** The server can pause for many seconds during `/minecraft:reload`. Test on staging and reload with players offline. Wait for a complete snapshot before reconnecting to refresh JEI. Large snapshots and concurrent requests can exceed the client timeout. Keep the previous server and client profiles for rollback.

## 0.2.0-rc.3

### Paper and Fabric

- Restore enchantment tooltips on Paper 26.3 build 272 and include 17 ALI supplemental loot resources. Datapacks can override these entries for display without changing gameplay drops.
- Check the Paper target and the Native and Access fingerprints at startup. Use `/lootproxy status` to inspect snapshot health, skipped resources and transfers.
- Combine pending reload notifications into one rebuild. Reconnect after a successful reload to refresh JEI.
- Verify the exact Fabric ALI and ACI pair offline against `release-manifest.json`. A same-name ACI 1.7.0 download can use an incompatible tooltip format.

### Infrastructure

- Separate local build instructions and portable Python tests from the Ubuntu game setup.
- Validate proposed merges and main pushes in CI. Exercise JEI with and without JReiProxyServer and test interrupted transfers, reloads and recovery.
- Capture bounded, sanitized diagnostics when a performance scenario stalls.
- Separate reload and synchronization measurements. Replay raw performance samples against reviewed reference data for certification.
- For newer versions, follow the [current release procedure](docs/distribution.md#verify-and-publish-a-candidate).
- Document installation, verification and rollback for the rc.3 kit.

### Known limits

- **Datapack reloads can pause gameplay.** Schedule `/minecraft:reload` during maintenance with players offline. The bridge rebuilds loot data on the server thread. Wait for a successful snapshot in `/lootproxy status` before players reconnect to refresh JEI.
- Two [controlled trials](https://github.com/yevgmaksimovvv/LootProxyServer/issues/55#issuecomment-7878917136) recorded reload ticks of 1.563 s and 1.166 s. A [stress test](https://github.com/yevgmaksimovvv/LootProxyServer/issues/56#issuecomment-7878921003) recorded a 40.923 s tick including 21.554 s of snapshot work. The server and ten client processes shared a host, so the test cannot isolate the bridge's contribution or predict a production pause.
- Large snapshots or simultaneous requests can exceed the client's 30-second timeout.
- A completed transfer can contain partial data. Arbitrary plugin rewards are outside the bridge's scope.
- Hosted performance results do not certify a release.

## 0.2.0-rc.2

- Restart a pending ALI transfer when the client retries after the request interval.
- Cover timeout recovery, fair scheduling, disconnect cleanup and failed sends with unit tests.
- Run PMD, CPD and SpotBugs in the build and verify release JAR contents and license texts.
- Log total snapshot construction time.

## 0.2.0-rc.1

- Use the original ALI/ACI engine and Fabric client instead of the legacy JSON protocol.
- Support Paper through a startup access-widener agent.
- Encode bounded plugin messages with ALI's own packet codecs.
- Verify weighted and nested loot through the actual JEI recipe index.
- Remove the legacy companion client from the current source tree.

This is a release candidate. See the installation and scope notes in the README.

## 0.1.0

- Initial Paper plugin and Fabric JEI companion.
- Server-side mob loot synchronization, without calculated probabilities.
