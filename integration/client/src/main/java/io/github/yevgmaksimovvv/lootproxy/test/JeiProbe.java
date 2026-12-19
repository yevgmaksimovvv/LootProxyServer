package io.github.yevgmaksimovvv.lootproxy.test;

import com.yanny.aci.api.NumberInterval;
import com.yanny.ali.api.IDataNode;
import com.yanny.ali.api.IItemNode;
import com.yanny.ali.api.ITradeNode;
import com.yanny.ali.api.ListNode;
import com.yanny.ali.compatibility.common.BlockLootType;
import com.yanny.ali.compatibility.common.EntityLootType;
import com.yanny.ali.compatibility.common.GameplayLootType;
import com.yanny.ali.compatibility.common.IType;
import com.yanny.ali.compatibility.common.TradeLootType;
import com.yanny.ali.jei.compatibility.jei.RecipeHolder;
import mezz.jei.api.IModPlugin;
import mezz.jei.api.JeiPlugin;
import mezz.jei.api.constants.VanillaTypes;
import mezz.jei.api.recipe.RecipeIngredientRole;
import mezz.jei.api.recipe.types.IRecipeType;
import mezz.jei.api.runtime.IJeiRuntime;
import net.minecraft.resources.Identifier;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.block.Blocks;

import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.function.Predicate;

@JeiPlugin
public final class JeiProbe implements IModPlugin {
    private static volatile IJeiRuntime runtime;
    private static final java.util.concurrent.atomic.AtomicLong GENERATION = new java.util.concurrent.atomic.AtomicLong();

    static long generation() { return GENERATION.get(); }
    private static final IRecipeType<RecipeHolder<EntityLootType>> ENTITY = type("entity_loot");
    private static final IRecipeType<RecipeHolder<BlockLootType>> BLOCK = type("block_loot");
    private static final IRecipeType<RecipeHolder<GameplayLootType>> CHEST = type("chest_loot");
    private static final IRecipeType<RecipeHolder<GameplayLootType>> FISHING = type("fishing_loot");
    private static final IRecipeType<RecipeHolder<TradeLootType>> TRADE = type("trade_loot");

    @SuppressWarnings("unchecked")
    private static <T extends IType> IRecipeType<RecipeHolder<T>> type(String name) {
        return (IRecipeType<RecipeHolder<T>>) (IRecipeType<?>)
                IRecipeType.create("ali", name, RecipeHolder.class);
    }

    @Override
    public Identifier getPluginUid() {
        return Identifier.parse("lootproxy_test:jei_probe");
    }

    @Override
    public void onRuntimeAvailable(IJeiRuntime value) {
        runtime = value;
        GENERATION.incrementAndGet();
    }

    @Override
    public void onRuntimeUnavailable() {
        runtime = null;
    }

    static void showZombieDrop() {
        var focus = runtime.getJeiHelpers().getFocusFactory().createFocus(
                RecipeIngredientRole.OUTPUT, VanillaTypes.ITEM_STACK, Items.NETHER_STAR.getDefaultInstance());
        var manager = runtime.getRecipeManager();
        var drops = manager.createRecipeLookup(ENTITY).limitFocus(List.of(focus)).get()
                .filter(row -> row.type().variant().toString().equals("minecraft:entities/zombie")).toList();
        require(drops.size() == 1, "Expected one indexed zombie override for the preview");
        runtime.getRecipesGui().showRecipes(manager.getRecipeCategory(ENTITY), drops, List.of(focus));
    }

    static boolean verify(boolean reloaded) {
        if (runtime == null) return false;

        Predicate<EntityLootType> zombieId = recipe -> recipe.variant().toString().equals("minecraft:entities/zombie");
        Item expected = reloaded ? Items.EMERALD : Items.NETHER_STAR;
        Item previous = reloaded ? Items.NETHER_STAR : Items.EMERALD;
        var zombie = lookup(ENTITY, RecipeIngredientRole.OUTPUT, expected, zombieId);
        if (zombie.isEmpty()) return false;

        // The original weighted and nested reference regression.
        requireChance(leaves(zombie.get().entry()), expected, 0.25f);
        requireAbsent(ENTITY, zombie.get(), previous, zombieId);
        requireChance(leaves(zombie.get().entry()), Items.DIAMOND, 1f);
        requireIndexed(ENTITY, RecipeIngredientRole.OUTPUT, Items.DIAMOND, zombieId);
        requireAbsent(ENTITY, zombie.get(), Items.ROTTEN_FLESH, zombieId);
        var cow = requireIndexed(ENTITY, RecipeIngredientRole.OUTPUT, Items.BEEF,
                recipe -> recipe.variant().toString().equals("minecraft:entities/cow"));
        requireChance(leaves(cow.entry()), Items.BEEF, 1f);

        Predicate<BlockLootType> ironId = recipe -> recipe.block() == Blocks.IRON_ORE;
        var iron = requireIndexed(BLOCK, RecipeIngredientRole.OUTPUT, Items.AMETHYST_SHARD, ironId);
        requireChance(leaves(iron.entry()), Items.AMETHYST_SHARD, 1f);
        requireCount(leaves(iron.entry()), Items.AMETHYST_SHARD, 3);
        requireAbsent(BLOCK, iron, Items.RAW_IRON, ironId);

        var diamond = requireIndexed(BLOCK, RecipeIngredientRole.OUTPUT, Items.DIAMOND,
                recipe -> recipe.block() == Blocks.DIAMOND_ORE);
        require(leaves(diamond.entry()).stream().anyMatch(leaf ->
                matches(leaf, Items.DIAMOND_ORE) && leaf.hasPredicates()),
                "Vanilla diamond ore lost its Silk Touch predicate flag");

        Predicate<GameplayLootType> treasureId = recipe -> recipe.id().toString().equals("minecraft:chests/buried_treasure");
        var treasure = requireIndexed(CHEST, RecipeIngredientRole.OUTPUT, Items.ECHO_SHARD, treasureId);
        requireChance(leaves(treasure.entry()), Items.ECHO_SHARD, 1f);
        requireAbsent(CHEST, treasure, Items.HEART_OF_THE_SEA, treasureId);
        requireIndexed(CHEST, RecipeIngredientRole.OUTPUT, Items.BONE,
                recipe -> recipe.id().toString().equals("minecraft:chests/desert_pyramid"));

        Predicate<GameplayLootType> fishingId = recipe -> recipe.id().toString().equals("minecraft:gameplay/fishing");
        var fishing = requireIndexed(FISHING, RecipeIngredientRole.OUTPUT, Items.PRISMARINE_SHARD, fishingId);
        requireChance(leaves(fishing.entry()), Items.PRISMARINE_SHARD, 1f);
        requireAbsent(FISHING, fishing, Items.COD, fishingId);

        verifyTrades();
        return true;
    }

    static boolean verifyUnavailable() {
        if (runtime == null) return false;
        // A newly initialized JEI runtime must not contain any ALI data after the failed request.
        require(runtime.getRecipeManager().createRecipeLookup(ENTITY).includeHidden().get().findAny().isEmpty(),
                "Failed rebuild left entity loot in JEI");
        require(runtime.getRecipeManager().createRecipeLookup(BLOCK).includeHidden().get().findAny().isEmpty(),
                "Failed rebuild left block loot in JEI");
        require(runtime.getRecipeManager().createRecipeLookup(CHEST).includeHidden().get().findAny().isEmpty(),
                "Failed rebuild left chest loot in JEI");
        require(runtime.getRecipeManager().createRecipeLookup(FISHING).includeHidden().get().findAny().isEmpty(),
                "Failed rebuild left fishing loot in JEI");
        require(runtime.getRecipeManager().createRecipeLookup(TRADE).includeHidden().get().findAny().isEmpty(),
                "Failed rebuild left trades in JEI");
        return true;
    }

    private static void verifyTrades() {
        Predicate<TradeLootType> farmerId = recipe -> recipe.id().toString().equals("minecraft:farmer");
        var farmer = requireIndexed(TRADE, RecipeIngredientRole.OUTPUT, Items.BREAD, farmerId);
        requireIndexed(TRADE, RecipeIngredientRole.INPUT, Items.WHEAT, farmerId);
        requireIndexed(TRADE, RecipeIngredientRole.OUTPUT, Items.EMERALD, farmerId);
        requireIndexed(TRADE, RecipeIngredientRole.INPUT, Items.EMERALD, farmerId);
        requireIndexed(TRADE, RecipeIngredientRole.OUTPUT, Items.AMETHYST_SHARD, farmerId);
        require(lookup(TRADE, RecipeIngredientRole.OUTPUT, Items.WHEAT, farmerId).isEmpty(),
                "Farmer cost incorrectly indexed as output");
        require(lookup(TRADE, RecipeIngredientRole.OUTPUT, Items.APPLE, farmerId).isEmpty(),
                "Farmer stale vanilla apple offer remains indexed");

        requireTrade(farmer.entry(), Items.WHEAT, 20, Items.EMERALD, 1);
        requireTrade(farmer.entry(), Items.EMERALD, 1, Items.BREAD, 6);
        requireTrade(farmer.entry(), Items.EMERALD, 2, Items.AMETHYST_SHARD, 4);
        require(leaves(farmer.entry()).stream().noneMatch(leaf -> matches(leaf, Items.APPLE)),
                "Farmer stale vanilla apple offer remains in tree");
    }

    private static <T extends IType> Optional<T> lookup(IRecipeType<RecipeHolder<T>> type,
            RecipeIngredientRole role, Item item, Predicate<T> identity) {
        var focus = runtime.getJeiHelpers().getFocusFactory().createFocus(
                role, VanillaTypes.ITEM_STACK, item.getDefaultInstance());
        return runtime.getRecipeManager().createRecipeLookup(type).limitFocus(List.of(focus)).get()
                .map(RecipeHolder::type).filter(identity).findFirst();
    }

    private static <T extends IType> T requireIndexed(IRecipeType<RecipeHolder<T>> type,
            RecipeIngredientRole role, Item item, Predicate<T> identity) {
        return lookup(type, role, item, identity).orElseThrow(() ->
                new IllegalStateException("ALI recipe missing from JEI index: " + type + " " + role + " " + item));
    }

    private static <T extends IType> void requireAbsent(IRecipeType<RecipeHolder<T>> type,
            T recipe, Item item, Predicate<T> identity) {
        require(leaves(recipe.entry()).stream().noneMatch(leaf -> matches(leaf, item)),
                "ALI displays stale loot: " + item);
        require(lookup(type, RecipeIngredientRole.OUTPUT, item, identity).isEmpty(),
                "ALI indexes stale loot: " + item);
    }

    private static List<IItemNode> leaves(IDataNode node) {
        var result = new ArrayList<IItemNode>();
        collect(node, result);
        return result;
    }

    private static void collect(IDataNode node, List<IItemNode> leaves) {
        if (node instanceof IItemNode item) leaves.add(item);
        if (node instanceof ListNode list) list.nodes().forEach(child -> collect(child, leaves));
    }

    private static boolean matches(IItemNode node, Item item) {
        return node.getItems().stream().anyMatch(stack -> stack.getItem() == item);
    }

    private static void requireChance(List<IItemNode> leaves, Item item, float chance) {
        require(leaves.stream().anyMatch(leaf -> matches(leaf, item)
                        && Math.abs(leaf.getChance() - chance) < 0.0001f),
                "ALI decoded drop probability differs from fixture: " + item + " expected " + chance);
    }

    private static boolean hasCount(List<IItemNode> leaves, Item item, int count) {
        return leaves.stream().anyMatch(leaf -> matches(leaf, item)
                && leaf.getCount().bounds().equals(NumberInterval.point(count)));
    }

    private static void requireCount(List<IItemNode> leaves, Item item, int count) {
        require(hasCount(leaves, item, count), "ALI decoded count differs: " + item + " expected " + count);
    }

    private static boolean containsTrade(IDataNode node, Item cost, int costCount, Item result, int resultCount) {
        if (node instanceof ITradeNode trade) {
            var items = leaves(node);
            return trade.getInputItems().size() == 1 && trade.getOutputItems().size() == 1
                    && trade.getInputItems().getFirst().getItem() == cost
                    && trade.getOutputItems().getFirst().getItem() == result
                    && hasCount(items, cost, costCount) && hasCount(items, result, resultCount);
        }
        return node instanceof ListNode list && list.nodes().stream().anyMatch(
                child -> containsTrade(child, cost, costCount, result, resultCount));
    }

    private static void requireTrade(IDataNode node, Item cost, int costCount, Item result, int resultCount) {
        require(containsTrade(node, cost, costCount, result, resultCount),
                "ALI decoded trade differs: " + costCount + " " + cost + " -> " + resultCount + " " + result);
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new IllegalStateException(message);
    }
}
