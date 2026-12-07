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
        plugin.getLogger().info("PERF STARTUP " + System.currentTimeMillis() + " "
                + plugin.getServer().getVersion());
    }

    @EventHandler public void reload(ServerResourcesReloadedEvent event) {
        plugin.getLogger().info("PERF RELOAD " + System.currentTimeMillis());
    }

    @EventHandler public void tick(ServerTickEndEvent event) {
        try {
            Runtime runtime = Runtime.getRuntime();
            ticks.write(System.currentTimeMillis() + "\t" + event.getTickNumber() + "\t"
                    + event.getTickDuration() + "\t" + (runtime.totalMemory() - runtime.freeMemory()) + "\n");
            if (event.getTickNumber() % 20 == 0) ticks.flush();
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
