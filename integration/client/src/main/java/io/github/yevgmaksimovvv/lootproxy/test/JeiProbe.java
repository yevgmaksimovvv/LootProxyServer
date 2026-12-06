package io.github.yevgmaksimovvv.lootproxy.test;

import com.yanny.ali.api.IDataNode;
import com.yanny.ali.api.IItemNode;
import com.yanny.ali.api.ListNode;
import com.yanny.ali.compatibility.common.EntityLootType;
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

import java.util.ArrayList;
import java.util.List;

@JeiPlugin
public final class JeiProbe implements IModPlugin {
    private static IJeiRuntime runtime;
    @SuppressWarnings("unchecked")
    private static final IRecipeType<RecipeHolder<EntityLootType>> TYPE =
            (IRecipeType<RecipeHolder<EntityLootType>>) (IRecipeType<?>)
                    IRecipeType.create("ali", "entity_loot", RecipeHolder.class);

    @Override
    public Identifier getPluginUid() {
        return Identifier.parse("lootproxy_test:jei_probe");
    }

    @Override
    public void onRuntimeAvailable(IJeiRuntime value) {
        runtime = value;
    }

    @Override
    public void onRuntimeUnavailable() {
        runtime = null;
    }

    static boolean verify() {
        if (runtime == null) return false;

        if ("1".equals(System.getenv("LOOTPROXY_SMOKE_ONEBLOCK"))) {
            return check("frog", Items.LILY_PAD, 1f)
                    && check("spider", Items.SLIME_BALL, 1f)
                    && check("chicken", Items.PUMPKIN_SEEDS, 0.25f)
                    && check("pig", Items.CARROT, 0.5f);
        }
        var leaves = lookup("zombie", Items.NETHER_STAR);
        if (leaves == null) return false;
        requireChance(leaves, Items.NETHER_STAR, 0.25f);
        requireChance(leaves, Items.DIAMOND, 1f);
        if (leaves.stream().anyMatch(leaf -> matches(leaf, Items.ROTTEN_FLESH))) {
            throw new IllegalStateException("ALI displays stale vanilla loot");
        }
        return true;
    }

    private static boolean check(String entity, Item item, float chance) {
        var leaves = lookup(entity, item);
        if (leaves == null) return false;
        requireChance(leaves, item, chance);
        return true;
    }

    private static List<IItemNode> lookup(String entity, Item item) {
        var focus = runtime.getJeiHelpers().getFocusFactory().createFocus(
                RecipeIngredientRole.OUTPUT, VanillaTypes.ITEM_STACK, item.getDefaultInstance());
        var recipe = runtime.getRecipeManager().createRecipeLookup(TYPE).limitFocus(List.of(focus)).get()
                .map(RecipeHolder::type)
                .filter(value -> value.variant().toString().equals("minecraft:entities/" + entity))
                .findFirst();
        if (recipe.isEmpty()) return null;
        var leaves = new ArrayList<IItemNode>();
        collect(recipe.get().entry(), leaves);
        return leaves;
    }

    private static void collect(IDataNode node, List<IItemNode> leaves) {
        if (node instanceof IItemNode item) leaves.add(item);
        if (node instanceof ListNode list) list.nodes().forEach(child -> collect(child, leaves));
    }

    private static boolean matches(IItemNode node, Item item) {
        return node.getItems().stream().anyMatch(stack -> stack.getItem() == item);
    }

    private static void requireChance(List<IItemNode> leaves, Item item, float chance) {
        if (leaves.stream().noneMatch(leaf -> matches(leaf, item) && Math.abs(leaf.getChance() - chance) < 0.0001f)) {
            throw new IllegalStateException("ALI decoded custom drop probability differs from fixture: " + item);
        }
    }
}
