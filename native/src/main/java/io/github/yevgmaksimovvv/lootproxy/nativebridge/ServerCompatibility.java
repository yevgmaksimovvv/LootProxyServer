package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import java.util.Properties;

final class ServerCompatibility {
    private ServerCompatibility() {}

    static String problem(String minecraft, String expected, Properties flags) {
        if (!"26.3".equals(minecraft)) return "Unsupported Minecraft " + minecraft + ". Use Paper for Minecraft 26.3.";
        if (!expected.matches("[0-9a-f]{64}")) return "Missing or invalid plugin fingerprint.";
        if (!Boolean.parseBoolean(flags.getProperty("lootproxy.ali.access.active"))) return "LootProxyAccess is not active.";
        if (flags.getProperty("lootproxy.ali.access.failed") != null) return "LootProxyAccess transformation failed.";
        String actual = flags.getProperty("lootproxy.ali.access.fingerprint");
        if (actual == null) return "The active LootProxyAccess agent reports no fingerprint.";
        if (!expected.equals(actual)) return "LootProxyNative and LootProxyAccess fingerprint mismatch.";
        return null;
    }
}
