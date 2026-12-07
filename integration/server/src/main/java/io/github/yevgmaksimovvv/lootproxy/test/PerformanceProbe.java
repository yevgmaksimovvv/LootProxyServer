package io.github.yevgmaksimovvv.lootproxy.test;

import com.destroystokyo.paper.event.server.ServerTickEndEvent;
import io.papermc.paper.event.server.ServerResourcesReloadedEvent;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.event.server.ServerLoadEvent;
import org.bukkit.plugin.java.JavaPlugin;

import java.io.BufferedWriter;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;

final class PerformanceProbe implements Listener, AutoCloseable {
    private final JavaPlugin plugin;
    private final BufferedWriter ticks;
    private java.util.Map<?, ?> activeTransfers;
    private Object bridge;
    private java.lang.reflect.Field snapshot;
    private Object published;

    PerformanceProbe(JavaPlugin plugin) {
        this.plugin = plugin;
        try {
            ticks = Files.newBufferedWriter(Path.of("performance-ticks.tsv"));
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
        plugin.getServer().getPluginManager().registerEvents(this, plugin);
        plugin.getServer().getMessenger().registerIncomingPluginChannel(plugin, "ali:request_loot_data",
                (channel, player, payload) -> plugin.getLogger().info("PERF REQUEST "
                        + player.getName() + " " + System.currentTimeMillis()));
    }

    @EventHandler public void startup(ServerLoadEvent event) {
        bridge = plugin.getServer().getPluginManager().getPlugin("LootProxyNative");
        if (bridge != null) {
            try {
                snapshot = bridge.getClass().getDeclaredField("snapshot");
                snapshot.setAccessible(true);
                var field = bridge.getClass().getDeclaredField("transfers");
                field.setAccessible(true);
                var queue = field.get(bridge);
                field = queue.getClass().getDeclaredField("transfers");
                field.setAccessible(true);
                activeTransfers = (java.util.Map<?, ?>) field.get(queue);
            } catch (ReflectiveOperationException e) {
                throw new IllegalStateException(e);
            }
        }
        plugin.getLogger().info("PERF STARTUP " + System.currentTimeMillis() + " "
                + plugin.getServer().getVersion());
    }

    @EventHandler public void reload(ServerResourcesReloadedEvent event) {
        plugin.getLogger().info("PERF RELOAD " + System.currentTimeMillis());
    }

    @EventHandler public void tick(ServerTickEndEvent event) {
        try {
            if (snapshot != null) {
                var current = (java.util.List<?>) snapshot.get(bridge);
                if (!current.isEmpty() && current != published) {
                    published = current;
                    plugin.getLogger().info("PERF SNAPSHOT_READY " + System.currentTimeMillis());
                }
            }
            Runtime runtime = Runtime.getRuntime();
            ticks.write(System.currentTimeMillis() + "\t" + event.getTickNumber() + "\t"
                    + event.getTickDuration() + "\t" + (runtime.totalMemory() - runtime.freeMemory()) + "\t"
                    + (activeTransfers == null ? 0 : activeTransfers.size()) + "\n");
            if (event.getTickNumber() % 20 == 0) ticks.flush();
        } catch (IllegalAccessException e) {
            throw new IllegalStateException(e);
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    @Override public void close() {
        try {
            ticks.close();
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }
}
