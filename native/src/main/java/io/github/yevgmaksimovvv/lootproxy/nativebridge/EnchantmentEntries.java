package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import net.minecraft.core.Holder;
import net.minecraft.world.item.enchantment.Enchantment;
import net.minecraft.world.item.enchantment.ItemEnchantments;
import java.util.LinkedHashMap;
import java.util.Map;

/** Supplies the Map expected by ALI's getMapTooltip without depending on Paper's private field type. */
public final class EnchantmentEntries {
    private EnchantmentEntries() {}

    public static Map<Holder<Enchantment>, Integer> asMap(ItemEnchantments value) {
        var entries = new LinkedHashMap<Holder<Enchantment>, Integer>();
        for (var entry : value.entrySet()) entries.put(entry.getKey(), entry.getIntValue());
        return entries;
    }
}
