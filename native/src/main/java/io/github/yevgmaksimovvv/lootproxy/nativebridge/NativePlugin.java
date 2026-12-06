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
import java.util.HashMap;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.logging.Level;
import java.nio.file.Files;

/** Paper lifecycle and transport only; extraction and probability evaluation are upstream ALI. */
public final class NativePlugin extends JavaPlugin implements Listener {
    private static final String REQUEST = RequestLootDataMessage.TYPE.id().toString();
    private static final Set<String> OUT = AliFrames.CHANNELS;
    private static final long REQUEST_INTERVAL_NANOS = 10_000_000_000L;
    private static final int FRAMES_PER_TICK = 4;

    private final Map<UUID, Iterator<AliFrames.Frame>> transfers = new LinkedHashMap<>();
    private final Map<UUID, Long> lastRequest = new HashMap<>();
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
            getLogger().info("Native ALI snapshot ready: " + data.compressedBytes() + " compressed bytes, " + (snapshot.size() - 2) + " chunks");
        } catch (Exception | LinkageError e) {
            transfers.clear();
            snapshot = List.of();
            getLogger().log(Level.SEVERE, "Native ALI snapshot unavailable", e);
        }
    }

    private void request(String channel, Player player, byte[] payload) {
        if (!REQUEST.equals(channel) || payload.length != 0 || snapshot.isEmpty()
                || !player.getListeningPluginChannels().containsAll(OUT)) return;
        var id = player.getUniqueId();
        long now = System.nanoTime();
        Long last = lastRequest.get(id);
        if (transfers.containsKey(id) || (last != null && now - last < REQUEST_INTERVAL_NANOS)) return;
        lastRequest.put(id, now);
        transfers.put(id, snapshot.iterator());
    }

    private void sendTick() {
        for (int i = 0; i < FRAMES_PER_TICK && !transfers.isEmpty(); i++) {
            var entry = transfers.entrySet().iterator().next();
            UUID id = entry.getKey();
            var frames = entry.getValue();
            transfers.remove(id);
            var player = getServer().getPlayer(id);
            if (player == null || !player.isOnline() || !player.getListeningPluginChannels().containsAll(OUT)) continue;
            try {
                if (frames.hasNext()) {
                    var frame = frames.next();
                    player.sendPluginMessage(this, frame.channel(), frame.bytes());
                }
                if (frames.hasNext()) transfers.put(id, frames);
            } catch (RuntimeException e) { getLogger().log(Level.WARNING, "ALI transfer failed for " + id, e); }
        }
    }

    @EventHandler
    public void reload(ServerResourcesReloadedEvent event) {
        getServer().getScheduler().runTask(this, this::rebuild);
    }
    @EventHandler public void quit(PlayerQuitEvent event) {
        var id = event.getPlayer().getUniqueId();
        transfers.remove(id);
        lastRequest.remove(id);
    }
    @Override public void onDisable() {
        transfers.clear();
        lastRequest.clear();
        snapshot = List.of();
        getServer().getMessenger().unregisterIncomingPluginChannel(this);
        getServer().getMessenger().unregisterOutgoingPluginChannel(this);
        if (registered) {
            PluginManager.getInstance().deregisterServerEvent();
            registered = false;
        }
    }
}
