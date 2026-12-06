package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import com.google.gson.JsonParser;
import com.mojang.serialization.JsonOps;
import com.yanny.ali.manager.PluginManager;
import com.yanny.ali.network.RequestLootDataMessage;
import io.papermc.paper.event.server.ServerResourcesReloadedEvent;
import net.minecraft.resources.FileToIdConverter;
import net.minecraft.world.level.storage.loot.LootTable;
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
    private boolean registered;

    @Override
    public void onEnable() {
        if (!Boolean.getBoolean("lootproxy.ali.access.active") || System.getProperty("lootproxy.ali.access.failed") != null) {
            getLogger().severe("Start Paper with the matching LootProxyAccess Java agent before enabling LootProxyNative.");
            getServer().getPluginManager().disablePlugin(this);
            return;
        }
        PaperPlatformHelper.configuration = getDataFolder().toPath();
        try {
            Files.createDirectories(PaperPlatformHelper.configuration);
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
            var converter = FileToIdConverter.json("fake_loot");
            var ops = provider.createSerializationContext(JsonOps.INSTANCE);
            for (var entry : converter.listMatchingResources(server.getResourceManager()).entrySet()) {
                try (var reader = entry.getValue().openAsReader()) {
                    var table = LootTable.DIRECT_CODEC.parse(ops, JsonParser.parseReader(reader)).getOrThrow();
                    fake.getLootTables().put(converter.fileToId(entry.getKey()), table);
                } catch (Exception e) {
                    getLogger().log(Level.WARNING, "Cannot parse fake loot " + entry.getKey(), e);
                }
            }
            engine.readLootTables(server.reloadableRegistries());
            if (System.getProperty("lootproxy.ali.access.failed") != null) {
                throw new IllegalStateException("Access transformation failed: " + System.getProperty("lootproxy.ali.access.failed"));
            }

            var data = AliFrames.encode(engine.getChunks(), server.overworld().registryAccess());
            snapshot = data.frames();
            getLogger().info("Native ALI snapshot ready: " + data.compressedBytes() + " compressed bytes, " + (snapshot.size() - 2) + " chunks, " + (System.nanoTime() - start) / 1_000_000 + " ms");
        } catch (Exception | LinkageError e) {
            transfers.clearTransfers();
            snapshot = List.of();
            getLogger().log(Level.SEVERE, "Native ALI snapshot unavailable", e);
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
