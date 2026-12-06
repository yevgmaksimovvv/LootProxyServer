package io.github.yevgmaksimovvv.lootproxy.client;

import mezz.jei.api.constants.VanillaTypes;
import mezz.jei.api.recipe.RecipeIngredientRole;
import mezz.jei.api.recipe.types.IRecipeType;
import mezz.jei.api.runtime.IJeiRuntime;
import net.minecraft.world.item.Items;
import java.util.List;

/** CI only: verify the original ALI JEI recipe and decoded chance, not our legacy category. */
final class NativeSmoke {
    @SuppressWarnings({"rawtypes","unchecked"})
    static boolean verify(IJeiRuntime runtime) {
        if (runtime == null) return false;
        try {
            Class<?> holder = Class.forName("com.yanny.ali.jei.compatibility.jei.RecipeHolder");
            IRecipeType type = IRecipeType.create("ali","entity_loot",holder);
            var focus = runtime.getJeiHelpers().getFocusFactory().createFocus(
                RecipeIngredientRole.OUTPUT, VanillaTypes.ITEM_STACK, Items.NETHER_STAR.getDefaultInstance());
            var recipes = runtime.getRecipeManager().createRecipeLookup(type).limitFocus(List.of(focus)).get().toList();
            for(Object recipe : recipes) {
                Object entity = holder.getMethod("type").invoke(recipe);
                if (!entity.getClass().getMethod("variant").invoke(entity).toString().equals("minecraft:entities/zombie")) continue;
                Object node = entity.getClass().getMethod("entry").invoke(entity);
                if (!hasChance(node, Items.NETHER_STAR, 0.25f) || !hasChance(node, Items.DIAMOND, 1f)) {
                    throw new IllegalStateException("ALI decoded custom drop probability differs from fixture");
                }
                if (hasItem(node, Items.ROTTEN_FLESH)) throw new IllegalStateException("ALI displays stale vanilla loot");
                return true;
            }
            return false;
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException("ALI native smoke API mismatch",e);
        }
    }

    private static boolean hasChance(Object node, net.minecraft.world.item.Item item, float chance) throws ReflectiveOperationException {
        Class<?> leaf = Class.forName("com.yanny.ali.api.IItemNode");
        if (leaf.isInstance(node)) {
            var stacks = (List<?>) leaf.getMethod("getItems").invoke(node);
            boolean matches = stacks.stream().anyMatch(x -> ((net.minecraft.world.item.ItemStack)x).getItem() == item);
            return matches && Math.abs(((Number)leaf.getMethod("getChance").invoke(node)).floatValue()-chance)<0.0001f;
        }
        if (Class.forName("com.yanny.ali.api.ListNode").isInstance(node)) {
            for(Object child : (List<?>)node.getClass().getMethod("nodes").invoke(node))
                if(hasChance(child,item,chance))return true;
        }
        return false;
    }
    private static boolean hasItem(Object node, net.minecraft.world.item.Item item) throws ReflectiveOperationException {
        Class<?> leaf = Class.forName("com.yanny.ali.api.IItemNode");
        if (leaf.isInstance(node)) {
            return ((List<?>)leaf.getMethod("getItems").invoke(node)).stream().anyMatch(x -> ((net.minecraft.world.item.ItemStack)x).getItem() == item);
        }
        if (Class.forName("com.yanny.ali.api.ListNode").isInstance(node)) {
            for(Object child : (List<?>)node.getClass().getMethod("nodes").invoke(node))
                if(hasItem(child,item))return true;
        }
        return false;
    }
}
