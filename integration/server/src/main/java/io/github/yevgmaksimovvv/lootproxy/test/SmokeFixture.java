package io.github.yevgmaksimovvv.lootproxy.test;

import org.bukkit.plugin.java.JavaPlugin;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.BiPredicate;

/** Test-only controller, running on the isolated server's tick thread. */
public final class SmokeFixture extends JavaPlugin {
    private static final Path COMMAND = Path.of("lootproxy-command.txt");
    private static final String FAILED = "lootproxy.ali.access.failed";

    private PerformanceProbe performance;
    private String rememberedFrames;

    @Override public void onEnable() {
        if (Boolean.getBoolean("lootproxy.transport")) new TransportProbe(this);
        if (Boolean.getBoolean("lootproxy.benchmark")) {
            performance = new PerformanceProbe(this);
        }
        getServer().getScheduler().runTaskTimer(this, this::poll, 1, 1);
    }

    @Override public void onDisable() {
        if (performance != null) performance.close();
    }

    private void poll() {
        if (!Files.exists(COMMAND)) return;
        try {
            String command = Files.readString(COMMAND).strip();
            Files.delete(COMMAND);
            if (command.startsWith("perf-disconnect:")) {
                int count = Integer.parseInt(command.substring("perf-disconnect:".length()));
                if (performance == null || count < 1 || count > 10 || getServer().getOnlinePlayers().size() != count)
                    throw new IllegalStateException("Unexpected performance client count");
                List.copyOf(getServer().getOnlinePlayers()).forEach(player -> player.kickPlayer("Performance phase complete"));
                getLogger().info("PERF DISCONNECTED " + count);
                return;
            }
            switch (command) {
                case "disconnect" -> {
                    if (getServer().getOnlinePlayers().size() != 1)
                        throw new IllegalStateException("Expected one client to disconnect");
                    getServer().getOnlinePlayers().forEach(player -> player.kickPlayer("Smoke phase complete"));
                    getLogger().info("SMOKE FIXTURE: kicked client");
                }
                case "reload" -> reloadResources();
                case "remember-frames", "changed-frames", "compare-frames" -> checkFrames(command);
                case "fail" -> failRebuild();
                case "fail-ready-log" -> failReadyLog();
                case "recover" -> {
                    System.clearProperty(FAILED);
                    reloadResources();
                }
                default -> throw new IllegalArgumentException(command);
            }
        } catch (Exception e) {
            getLogger().log(java.util.logging.Level.SEVERE, "SMOKE FIXTURE FAILURE", e);
        }
    }

    private void reloadResources() {
        if (!getServer().dispatchCommand(getServer().getConsoleSender(), "minecraft:reload"))
            throw new IllegalStateException("Resource reload command not dispatched");
    }

    private void checkFrames(String command) throws ReflectiveOperationException, NoSuchAlgorithmException {
        var plugin = getServer().getPluginManager().getPlugin("LootProxyNative");
        if (plugin == null) throw new IllegalStateException("Missing bridge");
        var frames = (List<?>) field(plugin, "snapshot").get(plugin);
        if (frames.size() < 3) throw new IllegalStateException("Incomplete snapshot");
        var digest = MessageDigest.getInstance("SHA-256");
        for (var frame : frames) {
            var channel = (String) method(frame, "channel").invoke(frame);
            var bytes = (byte[]) method(frame, "bytes").invoke(frame);
            digest.update(channel.getBytes(StandardCharsets.UTF_8));
            digest.update((byte) 0);
            digest.update(ByteBuffer.allocate(Integer.BYTES).putInt(bytes.length).array());
            digest.update(bytes);
        }
        var actual = HexFormat.of().formatHex(digest.digest());
        String result;
        if ("remember-frames".equals(command)) {
            rememberedFrames = actual;
            result = "remembered";
        } else {
            boolean same = "compare-frames".equals(command);
            if (rememberedFrames == null || actual.equals(rememberedFrames) != same)
                throw new IllegalStateException("Unexpected frame equality for " + command + " sha256=" + actual);
            result = same ? "identical" : "different";
        }
        getLogger().info("SMOKE FIXTURE: " + result + " frames count=" + frames.size() + " sha256=" + actual);
    }

    private void failReadyLog() throws ReflectiveOperationException {
        var plugin = getServer().getPluginManager().getPlugin("LootProxyNative");
        if (plugin == null) throw new IllegalStateException("Missing bridge");
        var status = field(plugin, "status").get(plugin);
        var generation = field(status, "generation");
        long before = generation.getLong(status);
        var snapshot = field(plugin, "snapshot");
        var frames = (List<?>) snapshot.get(plugin);
        var transfers = field(plugin, "transfers").get(plugin);
        var player = UUID.randomUUID();
        method(transfers, "request", UUID.class, List.class, long.class)
                .invoke(transfers, player, frames, System.nanoTime());
        var queue = (java.util.Map<?, ?>) field(transfers, "transfers").get(transfers);
        var pending = queue.get(player);
        if (pending == null) throw new IllegalStateException("Expected a pending transfer");

        var logger = plugin.getLogger();
        var original = logger.getFilter();
        var thrown = new AtomicBoolean();
        try {
            logger.setFilter(record -> {
                if (record.getMessage().startsWith("Native ALI snapshot ready:") && thrown.compareAndSet(false, true)) {
                    throw new IllegalStateException("Controlled ready log failure");
                }
                return original == null || original.isLoggable(record);
            });
            method(plugin, "rebuild").invoke(plugin);
        } finally {
            logger.setFilter(original);
        }
        var published = (List<?>) snapshot.get(plugin);
        if (!thrown.get() || generation.getLong(status) != before + 1 || published == frames
                || published.isEmpty() || queue.get(player) != pending) {
            throw new IllegalStateException("Ready log failure: injected=" + thrown + " before=" + before
                    + " after=" + generation.getLong(status) + " frames=" + published.size() + " pending=" + queue.size());
        }
        getLogger().info("SMOKE FIXTURE: ready log failure preserved snapshot, generation and transfer");
    }

    private void failRebuild() throws ReflectiveOperationException {
        // Seed an actual pending transfer and invoke the actual rebuild on one server tick,
        // so the normal sender cannot drain it before the failure. No production test hook.
        var plugin = getServer().getPluginManager().getPlugin("LootProxyNative");
        if (plugin == null) throw new IllegalStateException("Missing bridge");
        var snapshot = field(plugin, "snapshot");
        var queue = field(plugin, "transfers");
        var frames = (List<?>) snapshot.get(plugin);
        if (frames.isEmpty()) throw new IllegalStateException("No previous snapshot");
        var transfers = queue.get(plugin);
        method(transfers, "request", UUID.class, List.class, long.class)
                .invoke(transfers, UUID.randomUUID(), frames, System.nanoTime());
        if (((java.util.Map<?, ?>) field(transfers, "transfers").get(transfers)).isEmpty())
            throw new IllegalStateException("Expected a pending transfer before rebuild");
        System.setProperty(FAILED, "controlled smoke fixture failure");
        method(plugin, "rebuild").invoke(plugin);
        if (!((List<?>) snapshot.get(plugin)).isEmpty())
            throw new IllegalStateException("Failed rebuild retained previous snapshot");
        BiPredicate<UUID, Object> reject = (id, frame) -> {
            throw new IllegalStateException("Failed rebuild retained pending frame");
        };
        method(transfers, "sendTick", BiPredicate.class).invoke(transfers, reject);
        getLogger().info("SMOKE FIXTURE: failed rebuild discarded snapshot and pending transfer");
    }

    private static Field field(Object target, String name) throws ReflectiveOperationException {
        Field field = target.getClass().getDeclaredField(name);
        field.setAccessible(true);
        return field;
    }

    private static Method method(Object target, String name, Class<?>... types) throws ReflectiveOperationException {
        Method method = target.getClass().getDeclaredMethod(name, types);
        method.setAccessible(true);
        return method;
    }
}
