package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import com.yanny.ali.manager.PluginManager;
import com.yanny.ali.network.RequestLootDataMessage;
import io.papermc.paper.ServerBuildInfo;
import io.papermc.paper.event.server.ServerResourcesReloadedEvent;
import net.minecraft.core.registries.Registries;
import org.bukkit.command.Command;
import org.bukkit.command.CommandSender;
import org.bukkit.craftbukkit.CraftServer;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.event.player.PlayerQuitEvent;
import org.bukkit.plugin.java.JavaPlugin;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.List;
import java.util.logging.Level;

/** Paper lifecycle and transport only; extraction and probability evaluation are upstream ALI. */
public final class NativePlugin extends JavaPlugin implements Listener {
    private String requestChannel;
    private final TransferQueue<AliFrames.Frame> transfers = new TransferQueue<>();
    private List<AliFrames.Frame> snapshot = List.of();
    private final SnapshotStatus status = new SnapshotStatus();
    private boolean registered;
    private long lastReloadNanos;
    private RebuildScheduler rebuilds;

    @Override public boolean onCommand(CommandSender sender, Command command, String label, String[] args) {
        return status.send(sender, args, transfers);
    }

    @Override
    public void onEnable() {
        var build = ServerBuildInfo.buildInfo();
        var number = build.buildNumber();
        getLogger().info("Detected " + build.brandName() + " for Minecraft " + build.minecraftVersionId()
                + " build " + (number.isPresent() ? number.getAsInt() : "unknown"));
        String problem;
        try (var stream = getResource("META-INF/lootproxy/plugin.sha256")) {
            String expected = stream == null ? "" : new String(stream.readAllBytes(), StandardCharsets.US_ASCII);
            problem = ServerCompatibility.problem(build.minecraftVersionId(), expected, System.getProperties());
        } catch (IOException e) {
            problem = "Cannot read the plugin fingerprint.";
        }
        if (problem != null) {
            getLogger().severe(problem + " Install LootProxyNative and LootProxyAccess from the same build. "
                    + "Start Paper with -javaagent:lib/LootProxyAccess-<version>.jar before -jar and fully restart the JVM.");
            getServer().getPluginManager().disablePlugin(this);
            return;
        }
        try {
            requestChannel = RequestLootDataMessage.TYPE.id().toString();
            Files.createDirectories(getDataFolder().toPath());
            PluginManager.getInstance().registerCommonEvent();
        } catch (Exception | LinkageError e) {
            getLogger().log(Level.SEVERE, "ALI initialization failed", e);
            getServer().getPluginManager().disablePlugin(this);
            return;
        }
        var messenger = getServer().getMessenger();
        AliFrames.CHANNELS.forEach(channel -> messenger.registerOutgoingPluginChannel(this, channel));
        messenger.registerIncomingPluginChannel(this, requestChannel, this::request);
        getServer().getPluginManager().registerEvents(this, this);
        rebuilds = new RebuildScheduler(task -> getServer().getScheduler().runTask(this, task), this::rebuild);
        rebuilds.request();
        getServer().getScheduler().runTaskTimer(this, this::sendTick, 1, 1);
    }

    private void rebuild() {
        long start = System.nanoTime();
        long requested = lastReloadNanos;
        lastReloadNanos = 0;
        transfers.resetRetries();
        long registryRead, extracted, encoded, millis;
        SupplementalLoot.Counts counts;
        AliFrames.Snapshot data;
        try {
            var server = ((CraftServer) getServer()).getServer();
            var manager = PluginManager.getInstance();
            if (!registered) {
                manager.registerServerEvent(server.overworld());
                registered = true;
            } else manager.reloadServer();

            var engine = new AliEngine();
            var provider = server.reloadableRegistries().lookup();
            var fake = engine.getFakeLootDataManager(provider);
            counts = SupplementalLoot.load(server.getResourceManager(), provider, fake.getLootTables(), getLogger());
            long tables = provider.lookupOrThrow(Registries.LOOT_TABLE).listElements().count();
            registryRead = System.nanoTime();
            engine.readLootTables(server.reloadableRegistries());
            if (System.getProperty("lootproxy.ali.access.failed") != null) {
                throw new IllegalAccessException("Access transformation failed: " + System.getProperty("lootproxy.ali.access.failed"));
            }

            extracted = System.nanoTime();
            data = AliFrames.encode(engine.getChunks(), server.overworld().registryAccess());
            encoded = System.nanoTime();
            snapshot = data.frames();
            millis = (System.nanoTime() - start) / 1_000_000;
            status.published(millis, data.compressedBytes(), tables, counts);
        } catch (Exception | LinkageError e) {
            transfers.clearTransfers();
            snapshot = List.of();
            status.failed((System.nanoTime() - start) / 1_000_000, e);
            getLogger().log(Level.SEVERE, "Native ALI snapshot unavailable " + status.describe(transfers), e);
            return;
        }

        // Diagnostics cannot invalidate a published snapshot or interrupt queued transfers.
        try {
            if (Boolean.getBoolean("lootproxy.benchmark")) {
                long published = System.nanoTime();
                getLogger().info("PERF REBUILD eventWaitUs=" + (requested == 0 ? -1 : (start - requested) / 1000)
                        + " registryUs=" + (registryRead - start) / 1000
                        + " aliUs=" + (extracted - registryRead) / 1000
                        + " encodeUs=" + (encoded - extracted) / 1000
                        + " publishUs=" + (published - encoded) / 1000 + " publishedNs=" + published);
                getServer().getScheduler().runTask(this, () -> getLogger().info(
                        "PERF NEXT_TICK publishedNs=" + published + " delayUs=" + (System.nanoTime() - published) / 1000));
            }
            var level = counts.skipped() == 0 ? Level.INFO : Level.WARNING;
            getLogger().log(level, "Native ALI snapshot ready: " + data.compressedBytes() + " compressed bytes, "
                    + (snapshot.size() - 2) + " chunks, " + millis + " ms " + status.describe(transfers));
        } catch (RuntimeException | LinkageError e) {
            getServer().getLogger().log(Level.WARNING, "LootProxyNative snapshot published but diagnostics failed", e);
        }
    }

    private void request(String channel, Player player, byte[] payload) {
        if (!channel.equals(requestChannel) || payload.length != 0 || snapshot.isEmpty()
                || !player.getListeningPluginChannels().containsAll(AliFrames.CHANNELS)) return;
        transfers.request(player.getUniqueId(), snapshot, System.nanoTime());
    }

    private void sendTick() {
        transfers.sendTick((id, frame) -> {
            var player = getServer().getPlayer(id);
            if (player == null || !player.isOnline() || !player.getListeningPluginChannels().containsAll(AliFrames.CHANNELS)) return false;
            try {
                player.sendPluginMessage(this, frame.channel(), frame.bytes());
                return true;
            } catch (RuntimeException e) {
                getLogger().log(Level.WARNING, "ALI transfer failed for " + id, e);
                return false;
            }
        });
    }

    @EventHandler
    public void reload(ServerResourcesReloadedEvent event) {
        lastReloadNanos = System.nanoTime();
        rebuilds.request();
    }
    @EventHandler public void quit(PlayerQuitEvent event) {
        transfers.forget(event.getPlayer().getUniqueId());
    }
    @Override public void onDisable() {
        transfers.clear();
        snapshot = List.of();
        getServer().getMessenger().unregisterIncomingPluginChannel(this);
        getServer().getMessenger().unregisterOutgoingPluginChannel(this);
        if (registered) {
            PluginManager.getInstance().deregisterServerEvent();
            registered = false;
        }
    }
}
