package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import org.junit.jupiter.api.Test;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;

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

    private static byte[] resource(String path) throws IOException {
        try (var stream = SupplementalLootTest.class.getClassLoader().getResourceAsStream(path)) {
            assertNotNull(stream, path);
            return stream.readAllBytes();
        }
    }
}
