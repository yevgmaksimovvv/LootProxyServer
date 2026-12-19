# Changelog

## Unreleased

### Infrastructure

- Validate the proposed merge and main push in CI, with real Paper, Fabric and JEI integration and an operational performance matrix.
- Separate hosted performance diagnostics from controlled release certification.
- Capture bounded, sanitized diagnostics when a performance scenario stalls.
- Check release intent before building for publication and require an explicit stable publication mode.
- Document the rc.2 download, verification, installation and rollback path.

### Gameplay

- This update documents and verifies the existing ALI behavior. The published rc.2 kit is unchanged.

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
