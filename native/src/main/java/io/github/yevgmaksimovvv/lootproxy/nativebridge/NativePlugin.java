package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import com.yanny.ali.manager.PluginManager;
import com.yanny.ali.network.RequestLootDataMessage;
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
import java.util.List;
import java.util.Set;
import java.util.logging.Level;
import java.nio.file.Files;

/** Paper lifecycle and transport only; extraction and probability evaluation are upstream ALI. */
public final class NativePlugin extends JavaPlugin implements Listener {
    private static final String REQUEST = RequestLootDataMessage.TYPE.id().toString();
    private static final Set<String> OUT = AliFrames.CHANNELS;
    private final TransferQueue<AliFrames.Frame> transfers = new TransferQueue<>();
    private List<AliFrames.Frame> snapshot = List.of();
    private final SnapshotStatus status = new SnapshotStatus();
    private boolean registered;

    @Override public boolean onCommand(CommandSender sender, Command command, String label, String[] args) {
        return status.send(sender, args, transfers);
    }

    @Override
    public void onEnable() {
        if (!Boolean.getBoolean("lootproxy.ali.access.active") || System.getProperty("lootproxy.ali.access.failed") != null) {
            getLogger().severe("Start Paper with the matching LootProxyAccess Java agent before enabling LootProxyNative.");
            getServer().getPluginManager().disablePlugin(this);
            return;
        }
        try {
            Files.createDirectories(getDataFolder().toPath());
            PluginManager.getInstance().registerCommonEvent();
        } catch (Exception | LinkageError e) {
            getLogger().log(Level.SEVERE, "ALI initialization failed", e);
            getServer().getPluginManager().disablePlugin(this);
            return;
        }
        var messenger = getServer().getMessenger();
        OUT.forEach(channel -> messenger.registerOutgoingPluginChannel(this, channel));
        messenger.registerIncomingPluginChannel(this, REQUEST, this::request);
        getServer().getPluginManager().registerEvents(this, this);
        getServer().getScheduler().runTask(this, this::rebuild);
        getServer().getScheduler().runTaskTimer(this, this::sendTick, 1, 1);
    }

    private void rebuild() {
        long start = System.nanoTime();
        transfers.resetRetries();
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
            var counts = SupplementalLoot.load(server.getResourceManager(), provider, fake.getLootTables(), getLogger());
            long tables = provider.lookupOrThrow(Registries.LOOT_TABLE).listElements().count();
            engine.readLootTables(server.reloadableRegistries());
            if (System.getProperty("lootproxy.ali.access.failed") != null) {
                throw new IllegalAccessException("Access transformation failed: " + System.getProperty("lootproxy.ali.access.failed"));
            }

            var data = AliFrames.encode(engine.getChunks(), server.overworld().registryAccess());
            snapshot = data.frames();
            long millis = (System.nanoTime() - start) / 1_000_000;
            status.published(millis, data.compressedBytes(), tables, counts);
            var level = counts.skipped() == 0 ? Level.INFO : Level.WARNING;
            getLogger().log(level, "Native ALI snapshot ready: " + data.compressedBytes() + " compressed bytes, "
                    + (snapshot.size() - 2) + " chunks, " + millis + " ms " + status.describe(transfers));
        } catch (Exception | LinkageError e) {
            transfers.clearTransfers();
            snapshot = List.of();
            status.failed((System.nanoTime() - start) / 1_000_000, e);
            getLogger().log(Level.SEVERE, "Native ALI snapshot unavailable " + status.describe(transfers), e);
        }
    }

    private void request(String channel, Player player, byte[] payload) {
        if (!REQUEST.equals(channel) || payload.length != 0 || snapshot.isEmpty()
                || !player.getListeningPluginChannels().containsAll(OUT)) return;
        transfers.request(player.getUniqueId(), snapshot, System.nanoTime());
    }

    private void sendTick() {
        transfers.sendTick((id, frame) -> {
            var player = getServer().getPlayer(id);
            if (player == null || !player.isOnline() || !player.getListeningPluginChannels().containsAll(OUT)) return false;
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
        getServer().getScheduler().runTask(this, this::rebuild);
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
