package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import com.yanny.ali.network.LootDataChunkMessage;
import io.netty.buffer.Unpooled;
import net.minecraft.core.RegistryAccess;
import net.minecraft.network.FriendlyByteBuf;
import org.junit.jupiter.api.Test;

import java.nio.ByteBuffer;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class AliFramesTest {
    @Test
    void framesPreservePayloadAndOrderAcrossChunkAndSnapshotLimits() {
        int chunk = 24 * 1024, limit = 16 * 1024 * 1024;
        for (int length : new int[]{chunk - 1, chunk, chunk + 1, limit - 1, limit}) {
            byte[] source = new byte[length];
            for (int i = 0; i < length; i++) source[i] = (byte) (i ^ (i >>> 8) ^ (i >>> 16));
            var input = new ArrayList<LootDataChunkMessage>();
            for (int i = 0; i < length; i += 32768) {
                input.add(new LootDataChunkMessage(input.size(), Arrays.copyOfRange(source, i, Math.min(i + 32768, length))));
            }
            var snapshot = AliFrames.encode(input, RegistryAccess.EMPTY);
            assertEquals(length, snapshot.compressedBytes());
            var frames = snapshot.frames();
            int count = Math.ceilDiv(length, chunk);
            assertEquals(count + 2, frames.size());
            assertEquals("ali:loot_table_start", frames.getFirst().channel());
            assertArrayEquals(ByteBuffer.allocate(4).putInt(count).array(), frames.getFirst().bytes());
            assertEquals("ali:loot_table_done", frames.getLast().channel());
            assertEquals(0, frames.getLast().bytes().length);
            if (length == limit) {
                input.add(new LootDataChunkMessage(input.size(), new byte[1]));
                assertThrows(IllegalArgumentException.class, () -> AliFrames.encode(input, RegistryAccess.EMPTY));
            }
            for (int i = 0; i < count; i++) {
                var frame = frames.get(i + 1);
                assertEquals("ali:loot_data_chunk", frame.channel());
                var buffer = new FriendlyByteBuf(Unpooled.wrappedBuffer(frame.bytes()));
                try {
                    assertEquals(i, buffer.readInt());
                    assertArrayEquals(Arrays.copyOfRange(source, i * chunk, Math.min((i + 1) * chunk, length)),
                            buffer.readByteArray());
                    assertFalse(buffer.isReadable());
                } finally {
                    buffer.release();
                }
            }
        }
    }

    @Test
    void rejectsWrongSourceIndex() {
        var input = List.of(new LootDataChunkMessage(1, new byte[3]));
        assertThrows(IllegalArgumentException.class, () -> AliFrames.encode(input, RegistryAccess.EMPTY));
    }
}
