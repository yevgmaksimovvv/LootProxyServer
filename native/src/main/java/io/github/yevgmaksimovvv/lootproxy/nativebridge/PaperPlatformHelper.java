package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import com.yanny.ali.api.IPlugin;
import com.yanny.ali.platform.services.IPlatformHelper;
import com.yanny.ali.plugin.Plugin;
import net.minecraft.core.Holder;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.SpawnEggItem;
import org.bukkit.plugin.java.JavaPlugin;
import java.nio.file.Path;
import java.util.List;
import java.util.Optional;

public final class PaperPlatformHelper implements IPlatformHelper {
    private final List<IPlugin> plugins = List.of(new Plugin());

    @Override public List<IPlugin> getPlugins() { return plugins; }
    @Override public Path getConfiguration() { return JavaPlugin.getPlugin(NativePlugin.class).getDataFolder().toPath(); }
    @Override public Optional<Holder<Item>> getSpawnEggItem(EntityType<?> type) { return SpawnEggItem.byId(type); }
    @Override public String getModName(String id) { return id.equals("minecraft") ? "Minecraft" : id; }
}
