package io.github.yevgmaksimovvv.lootproxy.test;

import com.yanny.aci.manager.CoreClientRegistry;
import com.yanny.ali.api.IDataNode;
import com.yanny.ali.manager.PluginManager;
import com.yanny.ali.network.AbstractClient;
import com.yanny.ali.network.LootDataReader;
import com.yanny.ali.network.RequestLootDataMessage;
import net.minecraft.client.Minecraft;
import net.minecraft.resources.Identifier;
import org.slf4j.LoggerFactory;

import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.atomic.AtomicReference;

/** Test-only synchronized request driver, using the original ALI transport and decoder. */
final class PerformanceClient {
    private static final Path REQUEST = Path.of("performance-request.txt");
    private static final org.slf4j.Logger LOG = LoggerFactory.getLogger("lootproxy-smoke");
    private CompletableFuture<byte[]> pending;
    private long started;
    private int attempts;
    private String phase = "";
    private boolean initialLogged;

    void reset(String phase) {
        this.phase = phase;
        initialLogged = false;
        pending = null;
        attempts = 0;
    }

    void observeInitial(String currentPhase) {
        if (initialLogged || !phase.equals(currentPhase)) return;
        try {
            var promise = activePromise();
            if (!promise.isDone() || promise.isCompletedExceptionally()) return;
            byte[] data = promise.join();
            if (data.length == 0) throw new IllegalStateException("Initial ALI snapshot is empty");
            String digest = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(data));
            LOG.info("PERF INITIAL DATA {} {} {} {}", phase, System.currentTimeMillis(), data.length, digest);
            initialLogged = true;
        } catch (Exception e) {
            LOG.error("SMOKE FIXTURE FAILURE: initial ALI data probe", e);
            throw new IllegalStateException(e);
        }
    }

    void tick(Minecraft client) {
        try {
            if (pending == null) {
                if (!Files.exists(REQUEST)) return;
                if (System.currentTimeMillis() < Long.parseLong(Files.readString(REQUEST).strip())) return;
                Files.delete(REQUEST);
                attempts = 0;
                request();
            } else if (pending.isDone()) {
                byte[] data = pending.join();
                long ended = System.currentTimeMillis();
                var registry = PluginManager.getInstance().clientRegistry;
                var loot = new HashMap<Identifier, IDataNode>();
                var trades = new HashMap<Identifier, IDataNode>();
                var buffer = LootDataReader.decompress(data, client.level.registryAccess());
                try {
                    LootDataReader.decode(registry, buffer, loot, trades);
                    if (buffer.isReadable() || !loot.containsKey(Identifier.parse("minecraft:entities/zombie"))
                            || !loot.containsKey(Identifier.parse("lootproxy_perf:chests/perf_aaaa"))
                            || trades.isEmpty()) throw new IllegalStateException("Incomplete decoded snapshot");
                } finally {
                    buffer.release();
                }
                LOG.info("PERF COMPLETE {} {} {} {} {} {}", started, ended, attempts, data.length,
                        HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(data)), loot.size());
                pending = null;
            } else if (System.currentTimeMillis() - started >= 30_000) {
                if (attempts == 3) throw new IllegalStateException("Three benchmark requests timed out");
                request();
            }
        } catch (Exception e) {
            LOG.error("SMOKE FIXTURE FAILURE: benchmark client", e);
            throw new IllegalStateException(e);
        }
    }

    @SuppressWarnings("unchecked")
    private void request() throws ReflectiveOperationException {
        var registry = PluginManager.getInstance().clientRegistry;
        registry.clearReceivedData();
        pending = activePromise();
        started = System.currentTimeMillis();
        attempts++;
        LOG.info("PERF SEND {} {}", started, attempts);
        AbstractClient.INSTANCE.sendLootDataToPlayer(new RequestLootDataMessage());
    }

    @SuppressWarnings("unchecked")
    private CompletableFuture<byte[]> activePromise() throws ReflectiveOperationException {
        var field = CoreClientRegistry.class.getDeclaredField("activeDataPromise");
        field.setAccessible(true);
        return ((AtomicReference<CompletableFuture<byte[]>>) field.get(
                PluginManager.getInstance().clientRegistry)).get();
    }
}
