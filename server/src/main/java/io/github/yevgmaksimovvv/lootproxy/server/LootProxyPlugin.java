package io.github.yevgmaksimovvv.lootproxy.server;

import com.google.gson.JsonObject;
import com.mojang.serialization.JsonOps;
import io.github.yevgmaksimovvv.lootproxy.common.Wire;
import io.papermc.paper.event.server.ServerResourcesReloadedEvent;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.Registries;
import net.minecraft.world.level.storage.loot.LootTable;
import org.bukkit.craftbukkit.CraftServer;
import org.bukkit.entity.Player;
import org.bukkit.event.*;
import org.bukkit.event.player.PlayerQuitEvent;
import org.bukkit.plugin.java.JavaPlugin;
import java.util.*;

public final class LootProxyPlugin extends JavaPlugin implements Listener {
    private List<byte[]> snapshot = List.of();
    private final Map<UUID,Long> lastRequest = new HashMap<>();
    private final Map<UUID,Iterator<byte[]>> transfers = new LinkedHashMap<>();
    @Override public void onEnable() {
        var messenger = getServer().getMessenger();
        messenger.registerOutgoingPluginChannel(this, Wire.CHUNK);
        messenger.registerIncomingPluginChannel(this, Wire.REQUEST, this::request);
        getServer().getPluginManager().registerEvents(this,this);
        getServer().getScheduler().runTask(this,this::rebuild);
        getServer().getScheduler().runTaskTimer(this,this::sendTick,1,1);
    }
    @Override public void onDisable() {
        transfers.clear(); lastRequest.clear(); snapshot = List.of();
        getServer().getMessenger().unregisterIncomingPluginChannel(this);
        getServer().getMessenger().unregisterOutgoingPluginChannel(this);
    }
    @EventHandler public void reload(ServerResourcesReloadedEvent event) { getServer().getScheduler().runTask(this,this::rebuild); }
    @EventHandler public void quit(PlayerQuitEvent event) {
        UUID id = event.getPlayer().getUniqueId(); transfers.remove(id); lastRequest.remove(id);
    }
    private void rebuild() {
        try {
            var server = ((CraftServer)getServer()).getServer();
            var provider = server.reloadableRegistries().lookup();
            var registry = (Registry<LootTable>)provider.lookup(Registries.LOOT_TABLE).orElseThrow();
            var ops = provider.createSerializationContext(JsonOps.INSTANCE);
            var json = new JsonObject();
            for (var entry : registry.entrySet()) {
                String id = entry.getKey().identifier().toString();
                LootTable.DIRECT_CODEC.encodeStart(ops, entry.getValue()).resultOrPartial(
                    error -> getLogger().warning("Cannot fully encode " + id + ": " + error)
                ).ifPresent(value -> json.add(id,value));
            }
            snapshot = Wire.encode(json.toString());
            getLogger().info("Cached " + json.size() + " live loot tables in " + snapshot.size() + " frames");
        } catch (Exception e) {
            snapshot = List.of();
            getLogger().log(java.util.logging.Level.WARNING,"Loot snapshot unavailable",e);
        }
    }
    private void request(String channel, Player player, byte[] payload) {
        if (!channel.equals(Wire.REQUEST) || payload.length != 0 || snapshot.isEmpty()
                || !player.getListeningPluginChannels().contains(Wire.CHUNK)) return;
        UUID id = player.getUniqueId();
        long now = System.nanoTime();
        Long last = lastRequest.get(id);
        if (transfers.containsKey(id) || (last != null && now - last < 10_000_000_000L)) return;
        lastRequest.put(id,now);
        transfers.put(id,snapshot.iterator());
        getLogger().fine("Accepted loot snapshot request; sending " + snapshot.size() + " frames");
    }
    private void sendTick() {
        // Global budget and round-robin: no burst proportional to simultaneous clients.
        for (int i=0; i<4 && !transfers.isEmpty(); i++) {
            var entry = transfers.entrySet().iterator().next();
            UUID id = entry.getKey();
            Iterator<byte[]> chunks = entry.getValue();
            transfers.remove(id);
            Player player = getServer().getPlayer(id);
            if (player == null || !player.isOnline() || !player.getListeningPluginChannels().contains(Wire.CHUNK)) continue;
            try {
                if (chunks.hasNext()) player.sendPluginMessage(this,Wire.CHUNK,chunks.next());
                if (chunks.hasNext()) transfers.put(id,chunks);
            } catch (RuntimeException e) { getLogger().warning("Loot transfer failed for " + id + ": " + e.getMessage()); }
        }
    }
}
