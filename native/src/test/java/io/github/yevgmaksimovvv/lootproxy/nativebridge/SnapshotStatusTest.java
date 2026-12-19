package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import org.bukkit.command.CommandSender;
import org.junit.jupiter.api.Test;

import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class SnapshotStatusTest {
    @Test
    void startupPartialFailureAndRecoveryDoNotReuseStatistics() {
        var queue = new TransferQueue<String>();
        var status = new SnapshotStatus();
        assertTrue(status.describe(queue).contains("state=unavailable generation=0"));
        assertTrue(status.describe(queue).contains("lastSuccess=none"));
        status.published(12, 340, 800, new SupplementalLoot.Counts(16, 1, 0));
        String partial = status.describe(queue);
        assertTrue(partial.contains("state=partial generation=1"));
        assertTrue(partial.contains("knownSkips=1"));
        assertTrue(partial.contains("pages=unknown"));
        assertTrue(partial.contains("upstreamSkips=unknown"));
        status.failed(22, new NoSuchFieldError("hidden world name"));
        String failure = status.describe(queue);
        assertTrue(failure.contains("state=unavailable generation=2"));
        assertTrue(failure.contains("bytes=0"));
        assertFalse(failure.contains("hidden world name"));
        assertTrue(failure.contains("failure=NoSuchFieldError"));
        assertFalse(failure.contains("knownSkips=1"));
        status.published(33, 330, 800, new SupplementalLoot.Counts(17, 0, 0));
        String healthy = status.describe(queue);
        assertTrue(healthy.contains("state=complete generation=3"));
        assertTrue(healthy.contains("knownSkips=0"));
        assertTrue(healthy.contains("failure=none"));
        assertFalse(healthy.contains("lastSuccess=none"));
    }

    @Test
    void statusRequiresAnExplicitPermissionAndHasNoWriteOperation() {
        var queue = new TransferQueue<String>();
        var status = new SnapshotStatus();
        var output = new ArrayList<String>();
        var denied = sender(false, output);
        var allowed = sender(true, output);
        assertTrue(status.send(denied, new String[]{"status"}, queue));
        assertFalse(status.send(allowed, new String[]{"reload"}, queue));
        assertTrue(output.isEmpty());
        assertTrue(status.send(allowed, new String[]{"status"}, queue));
        assertEquals(List.of(status.describe(queue)), output);
    }

    private static CommandSender sender(boolean authorized, List<String> output) {
        return (CommandSender) Proxy.newProxyInstance(CommandSender.class.getClassLoader(),
                new Class<?>[]{CommandSender.class}, (proxy, method, args) -> switch (method.getName()) {
                    case "hasPermission" -> authorized && "lootproxy.status".equals(args[0]);
                    case "sendMessage" -> output.add((String) args[0]);
                    default -> throw new AssertionError(method);
                });
    }

    @Test
    void liveCountsRespectCooldownDisconnectAndGenerationBoundaries() {
        var queue = new TransferQueue<String>();
        var player = UUID.randomUUID();
        queue.request(player, List.of("start", "end"), 0);
        queue.request(player, List.of("too soon"), 1);
        assertEquals(1, queue.active());
        assertEquals(0, queue.retries());
        queue.request(player, List.of("again"), 10_000_000_000L);
        assertEquals(1, queue.retries());
        queue.resetRetries();
        assertEquals(1, queue.active());
        queue.forget(player);
        assertEquals(0, queue.active());
        queue.request(player, List.of("reconnect"), 10_000_000_001L);
        assertEquals(0, queue.retries());
        assertEquals(1, queue.active());
        assertFalse(new SnapshotStatus().describe(queue).contains(player.toString()));
    }
}
