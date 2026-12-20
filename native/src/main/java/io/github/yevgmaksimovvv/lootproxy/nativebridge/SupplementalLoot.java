package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import com.google.gson.JsonParseException;
import com.google.gson.JsonParser;
import com.mojang.serialization.JsonOps;
import net.minecraft.core.HolderLookup;
import net.minecraft.resources.FileToIdConverter;
import net.minecraft.resources.Identifier;
import net.minecraft.server.packs.resources.ResourceManager;
import net.minecraft.world.level.storage.loot.LootTable;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashSet;
import java.util.Map;
import java.util.logging.Level;
import java.util.logging.Logger;

/** Build a fresh ALI-only layer. Resolve the winning resource before opening or merging any pools. */
final class SupplementalLoot {
    private static final String ROOT = "data/minecraft/";
    private static final String INDEX = "META-INF/lootproxy/fake-loot.list";

    record Counts(int loaded, int skipped, int overrides) {}

    private SupplementalLoot() {}

    static Counts load(ResourceManager packs, HolderLookup.Provider provider, Map<Identifier, LootTable> target,
                       Logger logger) throws IOException {
        var converter = FileToIdConverter.json("fake_loot");
        var active = converter.listMatchingResources(packs);
        var files = new LinkedHashSet<Identifier>();
        try (var index = bundled(INDEX)) {
            for (String path : index.lines().toList()) {
                if (!path.startsWith(ROOT + "fake_loot/entities/") || !path.endsWith(".json")
                        || !files.add(Identifier.withDefaultNamespace(path.substring(ROOT.length())))) {
                    throw new IOException("Invalid ALI supplement index entry " + path);
                }
            }
            if (files.size() != 17) throw new IOException("Incomplete ALI supplement index");
        }
        int overrides = 0;
        for (var file : active.keySet()) {
            if (!files.add(file)) overrides++;
        }

        int skipped = 0;
        var ops = provider.createSerializationContext(JsonOps.INSTANCE);
        for (Identifier file : files) {
            var replacement = active.get(file);
            LootTable table;
            try (var reader = replacement == null ? bundled(ROOT + file.getPath()) : replacement.openAsReader()) {
                table = LootTable.DIRECT_CODEC.parse(ops, JsonParser.parseReader(reader)).getOrThrow(JsonParseException::new);
            } catch (IOException | JsonParseException e) {
                if (replacement == null) throw new IOException("Invalid packaged supplement " + file, e);
                // A broken override still masks its default. Other valid resources remain usable.
                skipped++;
                logger.log(Level.WARNING, "Cannot load fake loot " + file, e);
                continue;
            }
            target.put(converter.fileToId(file), table);
        }
        return new Counts(target.size(), skipped, overrides);
    }

    private static BufferedReader bundled(String path) throws IOException {
        var stream = SupplementalLoot.class.getResourceAsStream("/" + path);
        if (stream == null) throw new IOException("Missing packaged resource " + path);
        return new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8));
    }
}
