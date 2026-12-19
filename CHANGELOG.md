# Changelog

## Unreleased

## 0.2.0-rc.3

Prepared for review as an unpublished candidate. The published rc.2 kit is unchanged.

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
- Check release intent before building for publication and require an explicit stable publication mode.
- Verify the target commit and the certificate from the same workflow run before publishing.
- Document the rc.2 download, verification, installation and rollback path.

### Known limits

- Rebuilds still run on the server thread and can pause ticks. Large snapshots or simultaneous requests can exceed the client's 30-second timeout.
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
