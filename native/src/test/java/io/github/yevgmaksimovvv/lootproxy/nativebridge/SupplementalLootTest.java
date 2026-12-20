package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import net.minecraft.core.HolderLookup;
import net.minecraft.resources.Identifier;
import net.minecraft.server.packs.repository.ServerPacksSource;
import net.minecraft.server.packs.resources.IoSupplier;
import net.minecraft.server.packs.resources.Resource;
import net.minecraft.server.packs.resources.ResourceManager;
import net.minecraft.world.level.storage.loot.LootTable;
import org.junit.jupiter.api.Test;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.lang.reflect.Proxy;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.Map;
import java.util.logging.Logger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;

class SupplementalLootTest {
    @Test
    void packagedIndexCoversExactPinnedAliResources() throws IOException, NoSuchAlgorithmException {
        var digest = MessageDigest.getInstance("SHA-256");
        var paths = new String(resource("META-INF/lootproxy/fake-loot.list"), StandardCharsets.UTF_8).lines().toList();
        assertEquals(17, paths.size());
        assertEquals(17, paths.stream().distinct().count());
        for (String path : paths) {
            digest.update(path.getBytes(StandardCharsets.UTF_8));
            digest.update((byte) 0);
            digest.update(resource(path));
        }
        // Sorted paths and original bytes from ALI c8818b4, ali/fabric/src/main/generated.
        assertEquals("1435f044a0af201ba1946ee6644133c743a99e39441b3f27a7a8d89f3259b46d", HexFormat.of().formatHex(digest.digest()));
    }

    // Called after vanilla bootstrap in the packaged plugin + agent JVM.
    static void checkOverrides(HolderLookup.Provider provider) throws IOException {
        byte[] valid = """
                {"pools":[{"rolls":1,"entries":[{"type":"minecraft:item","name":"minecraft:emerald"}]}]}
                """.getBytes(StandardCharsets.UTF_8);
        checkOverride(provider, () -> { throw new IOException("open"); }, false);
        checkOverride(provider, () -> new ByteArrayInputStream(new byte[]{'{'}), false);
        checkOverride(provider, () -> new ByteArrayInputStream(valid) {
            @Override public void close() throws IOException {
                super.close();
                throw new IOException("close");
            }
        }, false);
        checkOverride(provider, () -> new ByteArrayInputStream(valid), true);
    }

    private static void checkOverride(HolderLookup.Provider provider, IoSupplier<InputStream> input,
                                      boolean accepted) throws IOException {
        var file = Identifier.withDefaultNamespace("fake_loot/entities/wither.json");
        var replacement = new Resource(ServerPacksSource.createVanillaPackSource().fullResources(), input);
        var packs = (ResourceManager) Proxy.newProxyInstance(ResourceManager.class.getClassLoader(),
                new Class<?>[]{ResourceManager.class}, (proxy, method, args) -> {
                    if (!method.getName().equals("listResources")) throw new AssertionError(method);
                    return Map.of(file, replacement);
                });
        var tables = new HashMap<Identifier, LootTable>();
        var logger = Logger.getAnonymousLogger();
        logger.setUseParentHandlers(false);
        var counts = SupplementalLoot.load(packs, provider, tables, logger);
        System.out.println("Wither override " + counts);
        assertEquals(new SupplementalLoot.Counts(accepted ? 17 : 16, accepted ? 0 : 1, 1), counts);
        assertEquals(accepted, tables.containsKey(Identifier.withDefaultNamespace("entities/wither")));
    }

    private static byte[] resource(String path) throws IOException {
        try (var stream = SupplementalLootTest.class.getClassLoader().getResourceAsStream(path)) {
            assertNotNull(stream, path);
            return stream.readAllBytes();
        }
    }
}
