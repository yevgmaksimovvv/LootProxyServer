# Verify a distribution

Keep the four JARs, `release-manifest.json`, `Architectury-MIT.txt` and
`SHA256SUMS` from **one build**. In the download directory run
`sha256sum -c SHA256SUMS` or `shasum -a 256 -c SHA256SUMS` on macOS.

Install only the two Fabric JARs in the client mods directory. Use the
[offline checker](../scripts/check_client.py) from the matching source revision
with Python 3.11 or later before starting Minecraft.

```sh
python3 scripts/check_client.py /path/to/release-manifest.json /path/to/mods
```

The check requires both exact filenames, original SHA-256 values and Fabric
IDs. It also checks other top-level JARs for duplicate IDs, including renamed
copies. A mismatch means you should remove the conflicting files and reinstall
the pair from the selected build. It does not check nested mods or replace the
Paper → Fabric → JEI integration test. Install Native as a Paper plugin and
Access as a startup agent following the [installation guide](../README.md#installation).

Historical releases without a JSON manifest keep their original checksum files.
In particular, [v0.2.0-rc.2](https://github.com/yevgmaksimovvv/LootProxyServer/releases/tag/v0.2.0-rc.2)
ships ACI with SHA-256 `187f71f85cecc4be84f1e7929bf3d1f544af768fd27ca56a78398e942eeda0f1`.
[Modrinth 2AGEDxxX](https://api.modrinth.com/v2/version/2AGEDxxX) has the same
filename and version but reads an additional boolean after the number. The
isolated decoder runs out of bytes on the 11-byte sample. This does not predict
the outcome of a full login.

## Trace and compare builds

Follow the repository, run ID and attempt in the release manifest to Actions.
Check the candidate commit, pinned upstream revision and the four SHA-256 values
against the build artifact. Local builds have null run fields. Checksums shipped
alongside the files cannot independently authenticate the publisher.

For each of two fresh checkouts at the same commit, use the [development
commands](../README.md#development) with `--no-build-cache` on both Gradle
invocations. Add `distributionInputs` to the Native invocation. Follow the
[build workflow](../.github/workflows/build.yml) to copy exactly the four JARs
into an empty `dist/`, then run the commands below.

```sh
python3 scripts/check_dist.py --create --candidate-sha "$(git rev-parse HEAD)"
python3 scripts/check_dist.py --candidate-sha "$(git rev-parse HEAD)"
python3 scripts/compare_dist.py /first/dist /second/dist
```

The comparison prints each unmodified archive hash and both generated member
names. Only a generated `PlatformMethods.class` path and its own internal class
name are normalized in memory. Any other member content change fails the
comparison. Never use this normalization for download verification.

Two clean macOS builds with OpenJDK 25.0.1 and Gradle 9.7.1 at the
[pinned upstream](https://github.com/yanny7/AdvancedLootInfo/tree/c8818b43eb006f68c342e40096ff1efa3e120fd9)
produced identical Native and Access bytes. ACI differed in the common helper
identifier and ALI in common, common-jei and common-rei. All other code and
resource bytes matched. Run the comparison again for each candidate.

## Inputs and notices

* Native embeds ALI/ACI common classes, the server tooltip adaptation, adjusted
  widening rules and 17 informational loot supplements. Native and Access retain
  the project MIT text in `LICENSE` and Yanny's MIT text in
  `LICENSE-AdvancedLootInfo`. Both Fabric JARs retain Yanny's `LICENSE`.
* Access relocates [ASM 9.10.1](https://repo.maven.apache.org/maven2/org/ow2/asm/asm/9.10.1/)
  and [Access Widener 2.1.0](https://maven.fabricmc.net/net/fabricmc/access-widener/2.1.0/).
  The source headers and artifacts were checked against the BSD-3-Clause and
  [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) texts. Both texts
  and a description of the bytecode changes are under `META-INF/licenses/`.
* The [Architectury Transformer 5.2.92 sources](https://maven.architectury.dev/dev/architectury/architectury-transformer/5.2.92/architectury-transformer-5.2.92-sources.jar)
  show that `TransformExpectPlatform` emits a helper returning the platform
  string. Its MIT header is preserved in the adjacent `Architectury-MIT.txt`
  without repacking either Fabric JAR.
* On an upstream update, review the revision diff, Gradle plugins, dependency
  declarations, widening rules, generated resources, codecs and notices.
  Review the Native and Access locks and verification metadata separately.
  Upstream Fabric compile dependencies and integration pins are distinct in
  the manifest. The project locks do not cover the separate upstream build.
  Minecraft, Paper, JEI, runtime mods and test fixtures stay out of the bundle.

## Verify and publish a candidate

1. On the owner's machine, use a clean checkout of the exact current public `main` SHA. Require successful full CI on that SHA. Authenticate GitHub CLI as the owner with access to the private controller and permission to publish in the public repository.
2. Follow [the public handoff and private dry run](calibration.md#prepare-and-replay-the-private-dry-run). Record the attempt-1 public and private run IDs as `PUBLIC_RUN` and `PRIVATE_RUN`. Set `SHA` to the reviewed candidate commit, `CONTROLLER_SHA` to the independently reviewed private dry-run controller commit and `BUDGET_SHA256` to the independently approved budget digest.
3. Extract the `LootProxyServer-build` artifact ZIP from the public handoff run into the checkout root. Put the approved guest runtime manifest at `ci-runtime/manifest.json`. Set `EVIDENCE` to a separate private directory containing only the 19 paired inputs and `dry-run.json`.

From the checkout root, check release intent before collecting evidence.

```sh
python3.11 scripts/release_candidate.py \
  --repo yevgmaksimovvv/LootProxyServer --version 0.2.0 \
  --candidate "$SHA" --mode stable
```

This preflight is read-only. With the evidence staged, run the full gate.

```sh
python3.11 scripts/release_candidate.py \
  --repo yevgmaksimovvv/LootProxyServer --version 0.2.0 \
  --candidate "$SHA" --mode stable \
  --public-run "$PUBLIC_RUN" --private-run "$PRIVATE_RUN" \
  --controller-sha "$CONTROLLER_SHA" --budget-sha256 "$BUDGET_SHA256" \
  --evidence-dir "$EVIDENCE"
```

The full gate checks both attempt-1 records on GitHub, binds the reviewed controller and budget to the candidate build, verifies the private job log and replays the measurements. The private dry run alone neither certifies a candidate for release nor publishes it.

After the full gate passes, repeat the same command with `--publish`. Stable mode creates the release and marks it Latest. Verify the resulting tag and target SHA, download all seven public assets and check all six entries in `SHA256SUMS`. Keep private run evidence out of the release. Use the [installation and rollback guide](install.md#install-v020) for the published kit.
