package io.github.yevgmaksimovvv.lootproxy.test;

import io.papermc.paper.event.server.ServerResourcesReloadedEvent;
import org.bukkit.craftbukkit.entity.CraftPlayer;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.player.PlayerQuitEvent;
import org.bukkit.plugin.Plugin;
import org.bukkit.plugin.messaging.PluginMessageListener;

import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;

/** One loopback player. Observe the real queue without modifying its state or clock. */
final class TransportProbe implements Listener {
    private static final String REQUEST = "ali:request_loot_data";
    private static final String DONE = "ali:loot_table_done";
    private final Plugin host;
    private final Plugin bridge;
    private final PluginMessageListener listener;
    private final Object queue;
    private final Map<?, ?> active;
    private final Map<?, ?> accepted;
    private String phase = "";
    private long generation;
    private Runnable pending;
    private Runnable afterSend;
    private long first;
    private int requests;

    TransportProbe(Plugin host) {
        this.host = host;
        bridge = host.getServer().getPluginManager().getPlugin("LootProxyNative");
        queue = field(bridge, "transfers");
        active = (Map<?, ?>) field(queue, "transfers");
        accepted = (Map<?, ?>) field(queue, "lastRequest");
        var messenger = host.getServer().getMessenger();
        var registrations = messenger.getIncomingChannelRegistrations(bridge, REQUEST);
        check(registrations.size() == 1, "Expected one ALI listener");
        listener = registrations.iterator().next().getListener();
        messenger.unregisterIncomingPluginChannel(bridge, REQUEST, listener);
        messenger.registerIncomingPluginChannel(host, REQUEST, this::request);
        host.getServer().getPluginManager().registerEvents(this, host);
        // Registered after the bridge's sender. Never schedule an extra send.
        host.getServer().getScheduler().runTaskTimer(host, this::observe, 1, 1);
    }

    private void request(String channel, Player player, byte[] payload) {
        try {
            var next = Files.readString(Path.of("transport-phase.txt")).strip();
            if (!next.equals(phase)) {
                phase = next;
                requests = 0;
                first = System.nanoTime();
            }
            check(++requests <= 3 && payload.length == 0, "Unexpected request");
            var id = player.getUniqueId();
            // Tag updates can trigger a second JEI registration on the same connection.
            if (requests > 1 && (phase.endsWith("-gap") || phase.endsWith("-overlap"))) {
                Object previous = accepted.get(id);
                listener.onPluginMessageReceived(channel, player, payload);
                check(previous != null && previous == accepted.get(id), "Unexpected extra accepted request");
                log("RELOAD_DUPLICATE_REJECTED");
                return;
            }
            Runnable deliver = () -> {
                Object previous = accepted.get(id);
                listener.onPluginMessageReceived(channel, player, payload);
                check(active.containsKey(id) && accepted.get(id) != previous, "Request not accepted");
                log("ACCEPT " + requests + " elapsedMs=" + (System.nanoTime() - first) / 1_000_000);
            };
            if (phase.endsWith("-gap")) {
                check(requests == 1, "Repeated deferred request");
                pending = deliver;
                log("DEFER");
                reload();
                return;
            }
            deliver.run();
            if (requests > 1) return;
            if (phase.endsWith("-initial")) {
                Object started = accepted.get(id);
                Object stream = active.get(id);
                listener.onPluginMessageReceived(channel, player, payload);
                check(accepted.get(id) == started && active.get(id) == stream, "Early duplicate restarted stream");
                log("REPLAY_REJECTED");
            } else if (phase.endsWith("-channel")) {
                // Fault injection into Paper's actual channel set, before the next driver tick.
                var channels = ((CraftPlayer) player).channels();
                check(channels.remove(DONE), "Missing registered DONE channel");
                log("CHANNEL_REMOVED");
                afterSend = () -> {
                    check(active.isEmpty() && accepted.containsKey(id), "Channel loss retained stream or lost cooldown");
                    check(channels.add(DONE), "Channel already present");
                    log("CHANNEL_RESTORED");
                };
            } else if (phase.endsWith("-disconnect") || phase.endsWith("-overlap")) {
                afterSend = () -> {
                    check(active.containsKey(id), "Expected live stream after first send tick");
                    log("IN_FLIGHT");
                    if (phase.endsWith("-disconnect")) player.kickPlayer("Interrupted transfer");
                    else reload();
                };
            }
        } catch (Exception e) {
            host.getLogger().log(java.util.logging.Level.SEVERE, "TRANSPORT FAILURE", e);
        }
    }

    private void reload() {
        var server = host.getServer();
        check(server.dispatchCommand(server.getConsoleSender(), "minecraft:reload"), "Reload dispatch failed");
    }

    @EventHandler(priority = EventPriority.MONITOR)
    public void reloaded(ServerResourcesReloadedEvent event) {
        log("EVENT");
        if (pending != null) {
            Runnable deliver = pending;
            pending = null;
            deliver.run();
        }
    }

    @EventHandler(priority = EventPriority.MONITOR)
    public void quit(PlayerQuitEvent event) {
        check(active.isEmpty() && accepted.isEmpty(), "Quit did not release queued stream and cooldown");
        log("QUIT");
    }

    private void observe() {
        try {
            long current = generation();
            if (current != generation) {
                generation = current;
                var frames = (List<?>) field(bridge, "snapshot");
                MessageDigest hash = MessageDigest.getInstance("SHA-256");
                // Hash only the compressed bytes from the packaged upstream chunk messages.
                for (int i = 1; i < frames.size() - 1; i++) {
                    var bytes = (byte[]) field(frames.get(i), "bytes");
                    var buffer = new net.minecraft.network.FriendlyByteBuf(io.netty.buffer.Unpooled.wrappedBuffer(bytes));
                    try {
                        check(buffer.readInt() == i - 1, "Wrong chunk index");
                        hash.update(buffer.readByteArray());
                        check(!buffer.isReadable(), "Trailing chunk bytes");
                    } finally {
                        buffer.release();
                    }
                }
                check(frames.size() > 4, "Need multiple send ticks");
                log("SNAPSHOT " + HexFormat.of().formatHex(hash.digest()) + " chunks=" + (frames.size() - 2));
            }
            if (afterSend != null) {
                Runnable action = afterSend;
                afterSend = null;
                action.run();
            }
        } catch (Exception e) {
            host.getLogger().log(java.util.logging.Level.SEVERE, "TRANSPORT FAILURE", e);
        }
    }

    private long generation() { return (long) field(field(bridge, "status"), "generation"); }

    private void log(String event) {
        host.getLogger().info("TRANSPORT " + phase + " " + event + " generation=" + generation()
                + " depth=" + active.size() + " retries=" + field(queue, "retries"));
    }

    private static Object field(Object target, String name) {
        try {
            var field = target.getClass().getDeclaredField(name);
            field.setAccessible(true);
            return field.get(target);
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException("TRANSPORT FAILURE", e);
        }
    }

    private static void check(boolean ok, String message) {
        if (!ok) throw new IllegalStateException("TRANSPORT FAILURE " + message);
    }
}
