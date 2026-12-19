package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import org.junit.jupiter.api.Test;

import java.util.Properties;

import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ServerCompatibilityTest {
    private static final String EXPECTED = "a".repeat(64);

    @Test
    void rejectsMissingFailedOldAndMismatchedAgents() {
        var flags = new Properties();
        assertTrue(ServerCompatibility.problem("26.3", EXPECTED, flags).contains("not active"));
        flags.setProperty("lootproxy.ali.access.active", "true");
        assertTrue(ServerCompatibility.problem("26.3", EXPECTED, flags).contains("no fingerprint"));
        flags.setProperty("lootproxy.ali.access.fingerprint", "b".repeat(64));
        assertTrue(ServerCompatibility.problem("26.3", EXPECTED, flags).contains("mismatch"));
        flags.setProperty("lootproxy.ali.access.fingerprint", EXPECTED);
        flags.setProperty("lootproxy.ali.access.failed", "failed target");
        assertTrue(ServerCompatibility.problem("26.3", EXPECTED, flags).contains("transformation failed"));
    }

    @Test
    void requiresTheTargetMinecraftVersionAndAValidPluginFingerprint() {
        var flags = new Properties();
        flags.setProperty("lootproxy.ali.access.active", "true");
        flags.setProperty("lootproxy.ali.access.fingerprint", EXPECTED);
        assertTrue(ServerCompatibility.problem("26.4", EXPECTED, flags).contains("26.3"));
        assertTrue(ServerCompatibility.problem("26.3", "", flags).contains("plugin fingerprint"));
        assertNull(ServerCompatibility.problem("26.3", EXPECTED, flags));
    }
}
