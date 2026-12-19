package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import com.yanny.ali.network.DoneMessage;
import com.yanny.ali.network.LootDataChunkMessage;
import com.yanny.ali.network.StartMessage;
import io.netty.buffer.Unpooled;
import net.minecraft.core.RegistryAccess;
import net.minecraft.network.RegistryFriendlyByteBuf;
import net.minecraft.network.codec.StreamCodec;

import java.util.ArrayList;
import java.util.List;
import java.util.Set;

final class AliFrames {
    private static final int CHUNK_SIZE = 24 * 1024;
    private static final int MAX_BYTES = 16 * 1024 * 1024;
    private static final String START = StartMessage.TYPE.id().toString();
    private static final String CHUNK = LootDataChunkMessage.TYPE.id().toString();
    private static final String DONE = DoneMessage.TYPE.id().toString();
    static final Set<String> CHANNELS = Set.of(START, CHUNK, DONE);

    record Frame(String channel, byte[] bytes) {}
    record Snapshot(List<Frame> frames, int compressedBytes) {}

    private AliFrames() {}

    static Snapshot encode(List<LootDataChunkMessage> source, RegistryAccess registry) {
        var input = new ArrayList<byte[]>(source.size());
        for (int i = 0; i < source.size(); i++) {
            var chunk = source.get(i);
            if (chunk.index() != i) throw new IllegalArgumentException("Unexpected ALI chunk index");
            input.add(chunk.data());
        }

        // Keep the tested 24 KiB data budget per frame. Paper 272 allows 1 MiB outbound.
        var chunks = ChunkSplitter.split(input, CHUNK_SIZE, MAX_BYTES);
        var frames = new ArrayList<Frame>(chunks.size() + 2);
        frames.add(new Frame(START, encode(StartMessage.CODEC, new StartMessage(chunks.size()), registry)));
        int total = 0;
        for (int i = 0; i < chunks.size(); i++) {
            byte[] data = chunks.get(i);
            total += data.length;
            frames.add(new Frame(CHUNK, encode(LootDataChunkMessage.CODEC, new LootDataChunkMessage(i, data), registry)));
        }
        frames.add(new Frame(DONE, encode(DoneMessage.CODEC, new DoneMessage(), registry)));
        return new Snapshot(List.copyOf(frames), total);
    }

    private static <T> byte[] encode(StreamCodec<RegistryFriendlyByteBuf, T> codec, T value, RegistryAccess registry) {
        var raw = Unpooled.buffer();
        try {
            codec.encode(new RegistryFriendlyByteBuf(raw, registry), value);
            byte[] bytes = new byte[raw.readableBytes()];
            raw.readBytes(bytes);
            return bytes;
        } finally {
            raw.release();
        }
    }
}
