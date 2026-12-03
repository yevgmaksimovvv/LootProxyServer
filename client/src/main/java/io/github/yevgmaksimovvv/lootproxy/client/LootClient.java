package io.github.yevgmaksimovvv.lootproxy.client;

import io.github.yevgmaksimovvv.lootproxy.common.*;
import net.fabricmc.api.ClientModInitializer;
import net.fabricmc.fabric.api.client.event.lifecycle.v1.ClientTickEvents;
import net.fabricmc.fabric.api.client.networking.v1.*;
import net.fabricmc.fabric.api.networking.v1.PayloadTypeRegistry;
import net.minecraft.client.Minecraft;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.network.RegistryFriendlyByteBuf;
import net.minecraft.network.codec.StreamCodec;
import net.minecraft.network.protocol.common.custom.CustomPacketPayload;
import net.minecraft.resources.Identifier;
import net.minecraft.tags.TagKey;
import java.util.*;
import org.slf4j.LoggerFactory;

public final class LootClient implements ClientModInitializer {
    private static final org.slf4j.Logger LOG = LoggerFactory.getLogger("lootproxy");
    private final Wire.Receiver receiver = new Wire.Receiver();
    private boolean connected, requested;
    private int ticks, attempts, lastActivity;
    private Object connection;
    private boolean complete;
    @Override public void onInitializeClient() {
        PayloadTypeRegistry.serverboundPlay().register(Request.TYPE,Request.CODEC);
        PayloadTypeRegistry.clientboundPlay().register(Chunk.TYPE,Chunk.CODEC);
        ClientPlayNetworking.registerGlobalReceiver(Chunk.TYPE,(packet,ctx) -> {
            Object source=ctx.client().getConnection();
            ctx.client().execute(() -> { if(source!=null && source==connection) accept(packet.bytes()); });
        });
        ClientPlayConnectionEvents.JOIN.register((handler,sender,client) -> {
            LOG.info("Joined server; waiting for loot protocol channel");
            connection=handler; connected=true; requested=false; complete=false; ticks=0; attempts=0; lastActivity=0; receiver.reset(); LootJei.replace(List.of());
        });
        ClientPlayConnectionEvents.DISCONNECT.register((handler,client) -> {
            connection=null; connected=false; requested=false; complete=false; receiver.reset(); LootJei.replace(List.of());
        });
        ClientTickEvents.END_CLIENT_TICK.register(client -> {
            if (!connected || complete) return;
            ticks++;
            if(requested && ticks-lastActivity>=1200) { requested=false; receiver.reset(); }
            if(requested || attempts>=3 || ticks%20!=0) return;
            if (ClientPlayNetworking.canSend(Request.TYPE)) {
                requested=true; attempts++; lastActivity=ticks;
                LOG.info("Requesting server loot snapshot (attempt {})",attempts);
                ClientPlayNetworking.send(new Request());
            } else if(ticks%200==0) {
                LOG.debug("Server loot request channel not advertised");
            }
        });
    }
    private void accept(byte[] bytes) {
        if (!connected || !requested || complete) return;
        lastActivity=ticks;
        try {
            var result=receiver.accept(bytes);
            if (result.isPresent()) {
                var pages = LootIndex.parse(Wire.decode(result.get()),LootClient::tagItems);
                LootJei.replace(pages);
                complete=true;
                LOG.info("Received {} server entity loot tables",pages.size());
            }
        } catch (Exception e) {
            receiver.reset(); LOG.warn("Rejected loot snapshot",e);
        }
    }
    private static List<String> tagItems(String tag) {
        try {
            var id = Identifier.parse(tag);
            var key = TagKey.create(Registries.ITEM,id);
            return BuiltInRegistries.ITEM.get(key).stream().flatMap(holders -> holders.stream())
                .map(holder -> BuiltInRegistries.ITEM.getKey(holder.value()).toString()).toList();
        } catch (RuntimeException e) { return List.of(); }
    }
    record Request() implements CustomPacketPayload {
        static final Type<Request> TYPE=new Type<>(Identifier.parse(Wire.REQUEST));
        static final StreamCodec<RegistryFriendlyByteBuf,Request> CODEC=StreamCodec.of((buf,value)->{},buf->new Request());
        @Override public Type<Request> type(){return TYPE;}
    }
    record Chunk(byte[] bytes) implements CustomPacketPayload {
        static final Type<Chunk> TYPE=new Type<>(Identifier.parse(Wire.CHUNK));
        static final StreamCodec<RegistryFriendlyByteBuf,Chunk> CODEC=StreamCodec.of(
            (buf,value)->buf.writeBytes(value.bytes),
            buf->{int n=buf.readableBytes(); if(n<9||n>Wire.CHUNK_BYTES+8) throw new IllegalArgumentException("Invalid loot chunk"); byte[] bytes=new byte[n];buf.readBytes(bytes);return new Chunk(bytes);});
        @Override public Type<Chunk> type(){return TYPE;}
    }
}
