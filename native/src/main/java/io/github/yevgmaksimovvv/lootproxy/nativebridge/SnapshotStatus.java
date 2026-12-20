package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import org.bukkit.command.CommandSender;
import java.time.Instant;

/** Main-thread operator view. ALI does not expose final page counts or its internal skips. */
final class SnapshotStatus {
    private long generation;
    private String state = "unavailable";
    private String lastSuccess = "none";
    private String failure = "not_built";
    private long durationMillis;
    private int bytes;
    private long registryTables;
    private SupplementalLoot.Counts supplements;

    void published(long millis, int compressedBytes, long tables, SupplementalLoot.Counts counts) {
        String success = Instant.now().toString();
        generation++;
        durationMillis = millis;
        bytes = compressedBytes;
        registryTables = tables;
        supplements = counts;
        state = counts.skipped() == 0 ? "complete" : "partial";
        lastSuccess = success;
        failure = "none";
    }

    void failed(long millis, Throwable cause) {
        generation++;
        state = "unavailable";
        durationMillis = millis;
        bytes = 0;
        supplements = null;
        failure = cause.getClass().getSimpleName();
    }

    String describe(TransferQueue<?> transfers) {
        String counts = supplements == null
                ? "registryTables=unknown supplements=unknown overrides=unknown knownSkips=unknown"
                : "registryTables=" + registryTables + " supplements=" + supplements.loaded()
                    + " overrides=" + supplements.overrides() + " knownSkips=" + supplements.skipped();
        return "state=" + state + " generation=" + generation + " buildMs=" + durationMillis
                + " bytes=" + bytes + " " + counts + " pages=unknown upstreamSkips=unknown"
                + " lastSuccess=" + lastSuccess + " failure=" + failure
                + " activeTransfers=" + transfers.active() + " retries=" + transfers.retries();
    }

    boolean send(CommandSender sender, String[] args, TransferQueue<?> transfers) {
        if (!sender.hasPermission("lootproxy.status")) return true;
        if (args.length != 1 || !"status".equalsIgnoreCase(args[0])) return false;
        sender.sendMessage(describe(transfers));
        return true;
    }
}
