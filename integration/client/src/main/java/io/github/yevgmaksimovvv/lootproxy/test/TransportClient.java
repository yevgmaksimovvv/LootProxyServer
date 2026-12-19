package io.github.yevgmaksimovvv.lootproxy.test;

import com.yanny.aci.manager.CoreClientRegistry;
import com.yanny.ali.manager.PluginManager;
import com.yanny.ali.network.DoneMessage;
import com.yanny.ali.network.LootDataChunkMessage;
import com.yanny.ali.network.RequestLootDataMessage;
import com.yanny.ali.network.StartMessage;
import io.netty.channel.Channel;
import io.netty.channel.ChannelDuplexHandler;
import io.netty.channel.ChannelHandlerContext;
import io.netty.channel.ChannelPromise;
import net.minecraft.network.Connection;
import net.minecraft.network.protocol.common.ClientboundCustomPayloadPacket;
import net.minecraft.network.protocol.common.ClientboundUpdateTagsPacket;
import net.minecraft.network.protocol.common.ServerboundCustomPayloadPacket;
import org.slf4j.LoggerFactory;

import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.atomic.AtomicReference;

/** Pass every packet through unchanged. Compare this trace to the original ACI promise. */
final class TransportClient extends ChannelDuplexHandler {
    private static final org.slf4j.Logger LOG = LoggerFactory.getLogger("lootproxy-smoke");
    private final String phase;
    private MessageDigest digest;
    private String payloadHash;
    private int chunks, index, attempts;
    private long started;

    private TransportClient(String phase) { this.phase = phase; }

    static void attach(Connection connection, String phase) {
        try {
            var field = Connection.class.getDeclaredField("channel");
            field.setAccessible(true);
            var pipeline = ((Channel) field.get(connection)).pipeline();
            pipeline.addBefore(pipeline.context(connection).name(), "transport-observer", new TransportClient(phase));
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException("TRANSPORT FAILURE", e);
        }
    }

    @Override public void write(ChannelHandlerContext context, Object message, ChannelPromise promise) throws Exception {
        if (message instanceof ServerboundCustomPayloadPacket packet && packet.payload() instanceof RequestLootDataMessage) {
            if (++attempts == 1) started = System.nanoTime();
            LOG.info("TRANSPORT {} REQUEST {} elapsedMs={}", phase, attempts, elapsed());
        }
        super.write(context, message, promise);
    }

    @Override public void channelRead(ChannelHandlerContext context, Object message) throws Exception {
        if (message instanceof ClientboundUpdateTagsPacket && attempts > 0) {
            LOG.info("TRANSPORT {} TAGS elapsedMs={}", phase, elapsed());
        }
        if (message instanceof ClientboundCustomPayloadPacket packet) {
            if (packet.payload() instanceof StartMessage start) {
                check(attempts > 0 && digest == null && start.totalMessages > 0);
                digest = MessageDigest.getInstance("SHA-256");
                chunks = start.totalMessages;
                index = 0;
                LOG.info("TRANSPORT {} START {} elapsedMs={}", phase, chunks, elapsed());
            } else if (packet.payload() instanceof LootDataChunkMessage chunk) {
                check(digest != null && chunk.index() == index && index < chunks && chunk.data().length <= 24 * 1024);
                index++;
                digest.update(chunk.data());
                // DataReceiver can complete synchronously when this chunk is forwarded, before DONE.
                if (index == chunks) {
                    payloadHash = HexFormat.of().formatHex(digest.digest());
                    LOG.info("TRANSPORT {} CHUNK {} sha256={}", phase, index, payloadHash);
                } else {
                    LOG.info("TRANSPORT {} CHUNK {}", phase, index);
                }
            } else if (packet.payload() instanceof DoneMessage) {
                check(digest != null && index == chunks);
                LOG.info("TRANSPORT {} DONE {} elapsedMs={}", phase, payloadHash, elapsed());
                digest = null;
            }
        }
        super.channelRead(context, message);
        // Pinned ALI handles these packets synchronously on the network thread.
        // Capture this specific promise before a tag update can replace it.
        if (message instanceof ClientboundCustomPayloadPacket packet && packet.payload() instanceof StartMessage) {
            var field = CoreClientRegistry.class.getDeclaredField("activeDataPromise");
            field.setAccessible(true);
            var active = (AtomicReference<?>) field.get(PluginManager.getInstance().clientRegistry);
            var hash = MessageDigest.getInstance("SHA-256");
            ((CompletableFuture<?>) active.get()).thenAccept(data ->
                    LOG.info("TRANSPORT {} ACI {}", phase, HexFormat.of().formatHex(hash.digest((byte[]) data))));
        }
    }

    private long elapsed() { return (System.nanoTime() - started) / 1_000_000; }

    private void check(boolean valid) {
        if (!valid) {
            LOG.error("TRANSPORT FAILURE {} unexpected frame at {}/{}", phase, index, chunks);
            throw new IllegalStateException("Invalid ALI frame sequence");
        }
    }
}
