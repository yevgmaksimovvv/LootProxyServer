package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import com.yanny.aci.manager.ClassKeyedMap;
import com.yanny.aci.tooltip.TooltipBuilder;
import com.yanny.aci.tooltip.TooltipContext;
import com.yanny.aci.tooltip.TooltipNodePalette;
import com.yanny.ali.api.IServerRegistry;
import com.yanny.ali.api.IServerUtils;
import com.yanny.ali.configuration.AliConfig;
import com.yanny.ali.language.Lang;
import com.yanny.ali.plugin.Plugin;
import com.yanny.ali.plugin.server.DataComponentTooltipUtils;
import net.minecraft.SharedConstants;
import net.minecraft.core.HolderLookup;
import net.minecraft.core.component.DataComponentType;
import net.minecraft.core.component.DataComponents;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.data.registries.VanillaRegistries;
import net.minecraft.server.Bootstrap;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.item.enchantment.Enchantments;
import net.minecraft.world.item.enchantment.ItemEnchantments;
import net.minecraft.world.level.storage.loot.LootTable;

import java.lang.classfile.ClassFile;
import java.lang.classfile.constantpool.MemberRefEntry;
import java.lang.reflect.Proxy;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.Objects;
import java.util.function.BiFunction;
import java.util.jar.JarFile;

/** Runs in a fresh JVM with the packaged bridge and agent, outside the JUnit class loader. */
public final class EnchantmentTooltipCheck {
    public static void main(String[] args) throws Exception {
        var source = DataComponentTooltipUtils.class.getProtectionDomain().getCodeSource().getLocation();
        System.out.println("ALI " + source + " Paper " + ItemEnchantments.class.getProtectionDomain().getCodeSource().getLocation());
        if (!Files.isSameFile(Path.of(source.toURI()), Path.of(args[0]))) {
            throw new AssertionError("Expected the packaged ALI handler from " + args[0]);
        }
        if (!Boolean.getBoolean("lootproxy.ali.access.active")) {
            throw new AssertionError("Missing LootProxyAccess agent");
        }
        LootTable.class.getField("pools"); // Verify the transformation even if the property was supplied manually.
        System.out.println("LootProxyAccess active, LootTable.pools widened");

        var err = System.err;
        var out = System.out;
        SharedConstants.tryDetectVersion();
        Bootstrap.bootStrap();
        System.setErr(err);
        System.setOut(out);
        var provider = VanillaRegistries.createWorldLookup();
        BuiltInRegistries.DATA_COMPONENT_INITIALIZERS.build(provider).forEach(pending -> pending.apply());
        SupplementalLootTest.checkOverrides(provider);
        var registry = tooltipRegistry(provider);
        TooltipContext.setPalette(new TooltipNodePalette("ali"));
        try {
            if (!DataComponentTooltipUtils.getItemEnchantmentsTooltip(registry, ItemEnchantments.EMPTY).build().isEmpty(false)) {
                throw new AssertionError("Unexpected empty-stack tooltip");
            }
            check(registry, new ItemStack(Items.DIAMOND_SWORD), DataComponents.ENCHANTMENTS, 4, 3);
            check(registry, new ItemStack(Items.ENCHANTED_BOOK), DataComponents.STORED_ENCHANTMENTS, 2, 1);
            System.out.println("Verified empty, sword and book with Curse of Vanishing, Sharpness and Unbreaking");
        } finally {
            TooltipContext.clearPalette();
        }
        if (System.getProperty("lootproxy.ali.access.failed") != null) {
            throw new AssertionError("Agent failed on " + System.getProperty("lootproxy.ali.access.failed"));
        }
        verifyPair(Path.of(args[0]), Path.of(args[1]));
        for (String archive : args) verifyDescriptors(Path.of(archive));
    }

    private static void verifyPair(Path plugin, Path agent) throws Exception {
        try (var bridge = new JarFile(plugin.toFile()); var access = new JarFile(agent.toFile())) {
            String descriptor = resource(bridge, "plugin.yml");
            if (descriptor.lines().noneMatch("api-version: '26.3'"::equals)) {
                throw new AssertionError("Unexpected packaged Paper API version");
            }
            String expected = resource(bridge, "META-INF/lootproxy/plugin.sha256");
            if (!expected.matches("[0-9a-f]{64}") || !expected.equals(resource(access, "META-INF/lootproxy/agent.sha256"))
                    || !expected.equals(System.getProperty("lootproxy.ali.access.fingerprint"))) {
                throw new AssertionError("Packaged bridge and active agent fingerprints differ");
            }
            for (String rules : new String[]{"ali.accesswidener", "aci.accesswidener"}) {
                if (!resource(bridge, rules).equals(resource(access, rules))) {
                    throw new AssertionError("Packaged access rules differ: " + rules);
                }
            }
            System.out.println("Verified Paper API 26.3 and agent pair " + expected);
        }
    }

    private static String resource(JarFile jar, String name) throws Exception {
        try (var stream = jar.getInputStream(Objects.requireNonNull(jar.getJarEntry(name), name))) {
            return new String(stream.readAllBytes(), StandardCharsets.UTF_8);
        }
    }

    private static void verifyDescriptors(Path archive) throws Exception {
        String owner = "net/minecraft/world/item/enchantment/ItemEnchantments";
        String removed = "Lit/unimi/dsi/fastutil/objects/Object2IntOpenHashMap;";
        try (var jar = new JarFile(archive.toFile())) {
            for (var entry : jar.stream().toList()) {
                String name = entry.getName();
                if (name.endsWith(".class")) {
                    var model = ClassFile.of().parse(jar.getInputStream(entry).readAllBytes());
                    for (var constant : model.constantPool()) {
                        if (constant instanceof MemberRefEntry ref && ref.owner().asInternalName().equals(owner)
                                && ref.type().stringValue().contains(removed)) {
                            throw new AssertionError(archive + " " + name + " references " + ref);
                        }
                    }
                } else if (name.endsWith(".accesswidener")) {
                    var rules = new String(jar.getInputStream(entry).readAllBytes(), StandardCharsets.UTF_8);
                    if (rules.lines().anyMatch(line -> line.contains(owner + " ") && line.contains(removed))) {
                        throw new AssertionError(archive + " " + name + " retains obsolete enchantment access");
                    }
                }
            }
        }
        System.out.println("Verified ItemEnchantments descriptors in " + archive.getFileName());
    }

    // Collect the actual ALI and ACI handlers without requiring a running ServerLevel or plugin directory.
    @SuppressWarnings("unchecked")
    private static IServerUtils tooltipRegistry(HolderLookup.Provider provider) {
        var values = new ClassKeyedMap<BiFunction<IServerUtils, Object, TooltipBuilder>>();
        var components = new HashMap<DataComponentType<?>, BiFunction<IServerUtils, Object, TooltipBuilder>>();
        var config = new AliConfig();
        var registry = Proxy.newProxyInstance(Plugin.class.getClassLoader(),
                new Class<?>[]{IServerRegistry.class, IServerUtils.class}, (proxy, method, args) -> {
                    var utils = (IServerUtils) proxy;
                    return switch (method.getName()) {
                        case "registerValueTooltip" -> values.put((Class<?>) args[0],
                                (BiFunction<IServerUtils, Object, TooltipBuilder>) args[1]);
                        case "registerDataComponentTypeTooltip" -> components.put((DataComponentType<?>) args[0],
                                (BiFunction<IServerUtils, Object, TooltipBuilder>) args[1]);
                        case "lookupProvider" -> provider;
                        case "getConfiguration" -> config;
                        case "getValueTooltip" -> Objects.requireNonNull(values.get(args[1].getClass())).apply(utils, args[1]);
                        case "getDataComponentTypeTooltip" -> Objects.requireNonNull(components.get(args[1])).apply(utils, args[2]);
                        default -> {
                            if (!method.getName().startsWith("register")) throw new AssertionError(method);
                            yield null;
                        }
                    };
                });
        new Plugin().registerServer((IServerRegistry) registry);
        return (IServerUtils) registry;
    }

    private static void check(IServerUtils registry, ItemStack stack, DataComponentType<ItemEnchantments> type,
                              int sharpnessLevel, int unbreakingLevel) {
        var provider = registry.lookupProvider();
        var enchantments = provider.lookupOrThrow(Registries.ENCHANTMENT);
        // Paper orders by ID (vanishing_curse last). ALI orders by display name (Curse of Vanishing first).
        var curse = enchantments.getOrThrow(Enchantments.VANISHING_CURSE);
        var sharpness = enchantments.getOrThrow(Enchantments.SHARPNESS);
        var unbreaking = enchantments.getOrThrow(Enchantments.UNBREAKING);
        var values = new ItemEnchantments.Mutable(ItemEnchantments.EMPTY);
        values.set(unbreaking, unbreakingLevel);
        values.set(sharpness, sharpnessLevel);
        values.set(curse, 1);
        stack.set(type, values.toImmutable());

        var actual = registry.getDataComponentTypeTooltip(registry, type, Objects.requireNonNull(stack.get(type))).build();
        // ACI interns complete trees in the bound palette, including child order and component text.
        var expected = TooltipBuilder.branch(b -> {
            b.add(TooltipBuilder.component(provider, curse.value().description())
                    .add(TooltipBuilder.value(1).build(Lang.Value.LEVEL)));
            b.add(TooltipBuilder.component(provider, sharpness.value().description())
                    .add(TooltipBuilder.value(sharpnessLevel).build(Lang.Value.LEVEL)));
            b.add(TooltipBuilder.component(provider, unbreaking.value().description())
                    .add(TooltipBuilder.value(unbreakingLevel).build(Lang.Value.LEVEL)));
        }).build(Lang.Branch.ENCHANTMENTS);
        if (actual != expected) {
            throw new AssertionError(stack + " expected Curse of Vanishing I, Sharpness " + sharpnessLevel + " then Unbreaking " + unbreakingLevel);
        }
    }
}
