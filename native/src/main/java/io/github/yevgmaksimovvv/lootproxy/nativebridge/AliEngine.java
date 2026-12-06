package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import com.yanny.ali.network.AbstractServer;
import com.yanny.ali.network.DoneMessage;
import com.yanny.ali.network.LootDataChunkMessage;
import com.yanny.ali.network.StartMessage;
import net.minecraft.server.level.ServerPlayer;

/** Extraction only. Paper schedules the encoded frames independently. */
final class AliEngine extends AbstractServer {
    @Override
    protected void sendStartMessage(ServerPlayer player, StartMessage message) {
        throw new UnsupportedOperationException("Use the Paper transfer queue");
    }

    @Override
    protected void sendLootDataChunkMessage(ServerPlayer player, LootDataChunkMessage message) {
        throw new UnsupportedOperationException("Use the Paper transfer queue");
    }

    @Override
    protected void sendDoneMessage(ServerPlayer player, DoneMessage message) {
        throw new UnsupportedOperationException("Use the Paper transfer queue");
    }
}
