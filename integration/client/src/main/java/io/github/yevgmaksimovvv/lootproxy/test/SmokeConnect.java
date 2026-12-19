package io.github.yevgmaksimovvv.lootproxy.test;

import net.fabricmc.api.ClientModInitializer;
import net.fabricmc.fabric.api.client.event.lifecycle.v1.ClientTickEvents;
import net.fabricmc.fabric.api.client.networking.v1.ClientPlayConnectionEvents;
import net.minecraft.client.gui.screens.ConnectScreen;
import net.minecraft.client.gui.screens.DisconnectedScreen;
import net.minecraft.client.gui.screens.TitleScreen;
import net.minecraft.client.multiplayer.ServerData;
import net.minecraft.client.multiplayer.resolver.ServerAddress;
import org.lwjgl.sdl.SDLMouse;
import org.slf4j.LoggerFactory;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

public final class SmokeConnect implements ClientModInitializer {
    private static final org.slf4j.Logger LOG = LoggerFactory.getLogger("lootproxy-smoke");
    private static final Path PHASE = Path.of("lootproxy-phase.txt");
    private String phase = "";
    private boolean joined, passed;
    private boolean smokeFixtures;
    private int ticks;
    private int previewTick, previewFrames;
    private long previousGeneration;
    private final PerformanceClient performance = new PerformanceClient();

    @Override public void onInitializeClient() {
        smokeFixtures = Files.isRegularFile(Path.of("lootproxy-smoke-fixtures"));
        LOG.info("SMOKE: initialized explicit client driver");
        ClientPlayConnectionEvents.INIT.register((handler, client) -> {
            if (phase.startsWith("transport-")) TransportClient.attach(handler.getConnection(), phase);
        });
        ClientPlayConnectionEvents.JOIN.register((handler, sender, client) -> {
            joined = true;
            LOG.info("SMOKE: joined isolated Paper [{}]", phase);
        });
        ClientPlayConnectionEvents.DISCONNECT.register((handler, client) -> {
            if (phase.startsWith("transport-")) {
                LOG.info("TRANSPORT {} LEFT", phase);
            } else if (joined) {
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
            if (phase.startsWith("transport-")) return;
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
                } else {
                    previewFrames++;
                    if (previewFrames == 1) {
                        // Minecraft 26.3 uses SDL. Move off the recipe to dismiss its hover tooltip.
                        SDLMouse.SDL_WarpMouseInWindow(client.getWindow().handle(), 4, 4);
                    }
                    if (previewFrames >= 40) {
                        previewTick = 0;
                        net.minecraft.client.Screenshot.grab(client.gameDirectory, "lootproxy-zombie.png",
                                client.gameRenderer.mainRenderTarget(), 1,
                                message -> LOG.info("SMOKE: JEI preview capture finished"));
                    }
                }
            }
            if (joined && ("unavailable".equals(phase) || "unavailable-reconnect".equals(phase))) {
                if (JeiProbe.generation() > previousGeneration && JeiProbe.verifyUnavailable()) {
                    previousGeneration = JeiProbe.generation();
                    passed = true;
                    LOG.info("SMOKE: fresh JEI runtime {} [{}]", previousGeneration, phase);
                    LOG.info("NATIVE SMOKE PASS: ALI unavailable [{}]", phase);
                }
            } else if (joined && !passed) {
                boolean freshRuntime = JeiProbe.generation() > previousGeneration;
                if (verifyLoot(freshRuntime)) {
                    passed = true;
                    if ("reconnect".equals(phase) && Files.exists(Path.of("capture-jei-preview")))
                        previewTick = ticks + 260;
                    if (phase.startsWith("perf-"))
                        LOG.info("PERF INITIAL READY {} {}", phase, System.currentTimeMillis());
                    else if (smokeFixtures)
                        LOG.info("SMOKE: fresh JEI runtime {} [{}]", JeiProbe.generation(), phase);
                    LOG.info("NATIVE SMOKE PASS: ALI JEI parity fixtures [{}]", phase);
                }
            }
        });
    }

    private boolean verifyLoot(boolean freshRuntime) {
        if (phase.startsWith("perf-")) {
            return performance.observeInitial() && freshRuntime && JeiProbe.verify(false);
        }
        if (smokeFixtures) {
            return freshRuntime && JeiProbe.verifySmoke(
                    !"initial".equals(phase) && !"reconnect".equals(phase),
                    "supplement-override".equals(phase));
        }
        return JeiProbe.verify("reload".equals(phase) || "recovery".equals(phase));
    }

    private static String requestedPhase() {
        try {
            return Files.exists(PHASE) ? Files.readString(PHASE).strip() : "";
        } catch (IOException e) {
            throw new IllegalStateException("Cannot read smoke phase", e);
        }
    }
}
