package io.github.yevgmaksimovvv.lootproxy.client;

import net.fabricmc.api.ClientModInitializer;
import net.fabricmc.fabric.api.client.event.lifecycle.v1.ClientTickEvents;
import net.fabricmc.fabric.api.client.networking.v1.ClientPlayConnectionEvents;
import net.minecraft.client.gui.screens.ConnectScreen;
import net.minecraft.client.gui.screens.TitleScreen;
import net.minecraft.client.multiplayer.ServerData;
import net.minecraft.client.multiplayer.resolver.ServerAddress;
import org.slf4j.LoggerFactory;

/** CI-only deterministic connection and JEI assertion. Not packaged in production. */
public final class SmokeConnect implements ClientModInitializer {
    private static final org.slf4j.Logger LOG = LoggerFactory.getLogger("lootproxy-smoke");
    private boolean started, joined, passed;
    private int ticks;
    @Override public void onInitializeClient() {
        LOG.info("SMOKE: initialized explicit client driver");
        ClientPlayConnectionEvents.JOIN.register((handler,sender,client) -> {
            joined=true;
            LOG.info("SMOKE: joined isolated Paper");
        });
        ClientPlayConnectionEvents.DISCONNECT.register((handler,client) -> {
            if(started && !passed) LOG.error("SMOKE: disconnected before assertions passed");
            joined=false;
        });
        ClientTickEvents.END_CLIENT_TICK.register(client -> {
            ticks++;
            var screen=client.gui.screen();
            if(ticks%200==0 && !passed)
                LOG.info("SMOKE: tick {}, screen {}, connected {}",ticks,screen==null?"none":screen.getClass().getName(),joined);
            if(!started && screen instanceof TitleScreen) {
                started=true;
                String address="127.0.0.1:25577";
                LOG.info("SMOKE: explicitly connecting to {}",address);
                ConnectScreen.startConnecting(screen,client,ServerAddress.parseString(address),
                    new ServerData("LootProxy CI",address,ServerData.Type.OTHER),false,null);
            }
            if(joined && !passed && net.fabricmc.loader.api.FabricLoader.getInstance().isModLoaded("ali")) {
                if(NativeSmoke.verify(LootJei.smokeRuntime())) {
                    passed=true;
                    LOG.info("NATIVE SMOKE PASS: ALI JEI lookup and decoded 25% chance");
                }
            } else if(joined && !passed && LootJei.hasVisibleDrop("minecraft:entities/zombie","minecraft:nether_star")
                && LootJei.hasVisibleDrop("minecraft:entities/zombie","minecraft:diamond")
                && LootJei.hasMobUsage("minecraft:entities/zombie","minecraft:nether_star")) {
                if(LootJei.hasVisibleDrop("minecraft:entities/zombie","minecraft:rotten_flesh"))
                    throw new IllegalStateException("SMOKE: stale vanilla zombie drop is visible");
                passed=true;
                LOG.info("SMOKE PASS: JEI output and usage searches include custom zombie drops and exclude vanilla rotten flesh");
            }
        });
    }
}
