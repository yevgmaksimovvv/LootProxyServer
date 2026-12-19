package io.github.yevgmaksimovvv.lootproxy.test;

import net.fabricmc.api.ClientModInitializer;
import net.fabricmc.fabric.api.client.event.lifecycle.v1.ClientTickEvents;
import net.fabricmc.fabric.api.client.networking.v1.ClientPlayConnectionEvents;
import net.minecraft.client.gui.screens.ConnectScreen;
import net.minecraft.client.gui.screens.DisconnectedScreen;
import net.minecraft.client.gui.screens.TitleScreen;
import net.minecraft.client.multiplayer.ServerData;
import net.minecraft.client.multiplayer.resolver.ServerAddress;
import org.slf4j.LoggerFactory;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

public final class SmokeConnect implements ClientModInitializer {
    private static final org.slf4j.Logger LOG = LoggerFactory.getLogger("lootproxy-smoke");
    private static final Path PHASE = Path.of("lootproxy-phase.txt");
    private String phase = "";
    private boolean joined, passed;
    private int ticks;
    private int previewTick, previewFrames;
    private long previousGeneration;
    private final PerformanceClient performance = new PerformanceClient();

    @Override public void onInitializeClient() {
        LOG.info("SMOKE: initialized explicit client driver");
        ClientPlayConnectionEvents.JOIN.register((handler, sender, client) -> {
            joined = true;
            LOG.info("SMOKE: joined isolated Paper [{}]", phase);
        });
        ClientPlayConnectionEvents.DISCONNECT.register((handler, client) -> {
            if (joined) {
                if (passed) LOG.info("SMOKE: disconnected after assertions [{}]", phase);
                else LOG.error("SMOKE: disconnected before assertions passed [{}]", phase);
            }
            joined = false;
        });
        ClientTickEvents.END_CLIENT_TICK.register(client -> {
            ticks++;
            var screen = client.gui.screen();
            if (ticks % 200 == 0 && !passed)
                LOG.info("SMOKE: tick {}, phase {}, screen {}, connected {}", ticks, phase,
                        screen == null ? "none" : screen.getClass().getName(), joined);
            if (!joined && (screen instanceof TitleScreen || screen instanceof DisconnectedScreen)) {
                String requested = requestedPhase();
                if (!requested.isEmpty() && !phase.equals(requested)) {
                    phase = requested;
                    passed = false;
                    previousGeneration = JeiProbe.generation();
                    performance.reset(phase);
                    String address = "127.0.0.1:25577";
                    LOG.info("SMOKE: explicitly connecting to {} [{}]", address, phase);
                    ConnectScreen.startConnecting(screen, client, ServerAddress.parseString(address),
                            new ServerData("LootProxy CI", address, ServerData.Type.OTHER), false, null);
                }
            }
            if (joined && passed) performance.tick(client);
            // Capture only the disposable happy-path fixture after its JEI assertions.
            if (joined && passed && previewTick > 0 && ticks >= previewTick) {
                // World loading and recipe updates can replace the screen after login.
                // Wait for chat to fade and require the actual JEI screen to remain visible.
                if (!(screen instanceof mezz.jei.api.runtime.IRecipesGui)) {
                    previewFrames = 0;
                    if (screen == null && (ticks - previewTick) % 20 == 0) {
                        LOG.info("SMOKE: opening the indexed zombie drop in JEI");
                        JeiProbe.showZombieDrop();
                    }
                } else if (++previewFrames >= 40) {
                    previewTick = 0;
                    net.minecraft.client.Screenshot.grab(client.gameDirectory, "lootproxy-zombie.png",
                            client.gameRenderer.mainRenderTarget(), 1,
                            message -> LOG.info("SMOKE: JEI preview capture finished"));
                }
            }
            if (joined && !passed) {
                if ("unavailable".equals(phase)) {
                    if (JeiProbe.verifyUnavailable()) {
                        passed = true;
                        LOG.info("NATIVE SMOKE PASS: ALI unavailable [{}]", phase);
                    }
                } else if ((!phase.startsWith("perf-") || (performance.observeInitial()
                        && JeiProbe.generation() > previousGeneration))
                        && JeiProbe.verify("reload".equals(phase) || "recovery".equals(phase))) {
                    passed = true;
                    if ("reconnect".equals(phase) && Files.exists(Path.of("capture-jei-preview")))
                        previewTick = ticks + 260;
                    if (phase.startsWith("perf-"))
                        LOG.info("PERF INITIAL READY {} {}", phase, System.currentTimeMillis());
                    LOG.info("NATIVE SMOKE PASS: ALI JEI parity fixtures [{}]", phase);
                }
            }
        });
    }

    private static String requestedPhase() {
        try {
            return Files.exists(PHASE) ? Files.readString(PHASE).strip() : "";
        } catch (IOException e) {
            throw new IllegalStateException("Cannot read smoke phase", e);
        }
    }
}
