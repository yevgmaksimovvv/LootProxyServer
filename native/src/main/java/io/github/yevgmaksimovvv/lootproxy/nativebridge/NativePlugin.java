package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import com.google.gson.JsonParser;
import com.mojang.serialization.JsonOps;
import com.yanny.ali.manager.PluginManager;
import com.yanny.ali.network.*;
import io.papermc.paper.event.server.ServerResourcesReloadedEvent;
import net.minecraft.resources.FileToIdConverter;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.level.storage.loot.LootTable;
import org.bukkit.craftbukkit.CraftServer;
import org.bukkit.entity.Player;
import org.bukkit.event.*;
import org.bukkit.event.player.PlayerQuitEvent;
import org.bukkit.plugin.java.JavaPlugin;
import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.util.*;
import java.util.logging.Level;

/** Paper lifecycle and transport only; extraction and probability evaluation are upstream ALI. */
public final class NativePlugin extends JavaPlugin implements Listener {
    private static final String REQUEST = "ali:request_loot_data";
    private static final String START = "ali:loot_table_start";
    private static final String CHUNK = "ali:loot_data_chunk";
    private static final String DONE = "ali:loot_table_done";
    private static final Set<String> OUT = Set.of(START, CHUNK, DONE);
    private static final int CHUNK_SIZE = 24 * 1024;
    private static final int MAX_BYTES = 64 * 1024 * 1024;
    private record Frame(String channel, byte[] bytes) {}
    private final Map<UUID, Iterator<Frame>> transfers = new LinkedHashMap<>();
    private final Map<UUID, Long> lastRequest = new HashMap<>();
    private List<Frame> snapshot = List.of();
    private AbstractServer engine;
    private boolean registered;

    @Override public void onEnable() {
        if (!Boolean.getBoolean("lootproxy.ali.access.active") || System.getProperty("lootproxy.ali.access.failed") != null) {
            getLogger().severe("Start Paper with the matching LootProxyAccess Java agent before enabling LootProxyNative.");
            getServer().getPluginManager().disablePlugin(this);
            return;
        }
        PaperPlatformHelper.configuration = getDataFolder().toPath();
        try {
            java.nio.file.Files.createDirectories(PaperPlatformHelper.configuration);
            engine = new AbstractServer() {
                @Override protected void sendStartMessage(ServerPlayer p, StartMessage m) { throw new UnsupportedOperationException("Use bounded Paper transport"); }
                @Override protected void sendLootDataChunkMessage(ServerPlayer p, LootDataChunkMessage m) { throw new UnsupportedOperationException("Use bounded Paper transport"); }
                @Override protected void sendDoneMessage(ServerPlayer p, DoneMessage m) { throw new UnsupportedOperationException("Use bounded Paper transport"); }
            };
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

            var provider = server.reloadableRegistries().lookup();
            var fake = engine.getFakeLootDataManager(provider);
            fake.clearLootTables();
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

            var bytes = new ByteArrayOutputStream();
            for (var chunk : engine.getChunks()) {
                if (chunk.data().length > MAX_BYTES - bytes.size()) throw new IllegalStateException("ALI snapshot exceeds 64 MiB");
                bytes.writeBytes(chunk.data());
            }
            if (bytes.size() == 0) throw new IllegalStateException("ALI generated an empty snapshot");
            snapshot = frames(bytes.toByteArray());
            getLogger().info("Native ALI snapshot ready: " + bytes.size() + " compressed bytes, " + (snapshot.size() - 2) + " chunks");
        } catch (Exception | LinkageError e) {
            snapshot = List.of();
            getLogger().log(Level.SEVERE, "Native ALI snapshot unavailable", e);
        }
    }

    private static List<Frame> frames(byte[] compressed) {
        int count = (compressed.length + CHUNK_SIZE - 1) / CHUNK_SIZE;
        var frames = new ArrayList<Frame>(count + 2);
        frames.add(new Frame(START, ByteBuffer.allocate(4).putInt(count).array()));
        for (int i = 0; i < count; i++) {
            int offset = i * CHUNK_SIZE;
            int length = Math.min(CHUNK_SIZE, compressed.length - offset);
            var buffer = new ByteArrayOutputStream(length + 8);
            buffer.writeBytes(ByteBuffer.allocate(4).putInt(i).array());
            int n = length;
            while ((n & ~0x7f) != 0) { buffer.write((n & 0x7f) | 0x80); n >>>= 7; }
            buffer.write(n);
            buffer.write(compressed, offset, length);
            frames.add(new Frame(CHUNK, buffer.toByteArray()));
        }
        frames.add(new Frame(DONE, new byte[0]));
        return List.copyOf(frames);
    }

    private void request(String channel, Player player, byte[] payload) {
        if (!REQUEST.equals(channel) || payload.length != 0 || snapshot.isEmpty()
                || !player.getListeningPluginChannels().containsAll(OUT)) return;
        var id = player.getUniqueId();
        long now = System.nanoTime();
        Long last = lastRequest.get(id);
        if (transfers.containsKey(id) || (last != null && now - last < 10_000_000_000L)) return;
        lastRequest.put(id, now);
        transfers.put(id, snapshot.iterator());
    }

    private void sendTick() {
        for (int i = 0; i < 4 && !transfers.isEmpty(); i++) {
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

    @EventHandler public void reload(ServerResourcesReloadedEvent event) {
        getServer().getScheduler().runTask(this, this::rebuild);
    }
    @EventHandler public void quit(PlayerQuitEvent event) {
        var id = event.getPlayer().getUniqueId();
        transfers.remove(id); lastRequest.remove(id);
    }
    @Override public void onDisable() {
        transfers.clear(); lastRequest.clear(); snapshot = List.of();
        getServer().getMessenger().unregisterIncomingPluginChannel(this);
        getServer().getMessenger().unregisterOutgoingPluginChannel(this);
        if (registered) { PluginManager.getInstance().deregisterServerEvent(); registered = false; }
    }
}
