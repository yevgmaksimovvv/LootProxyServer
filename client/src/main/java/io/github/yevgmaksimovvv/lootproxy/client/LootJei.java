package io.github.yevgmaksimovvv.lootproxy.client;

import io.github.yevgmaksimovvv.lootproxy.common.LootIndex;
import mezz.jei.api.*;
import mezz.jei.api.constants.VanillaTypes;
import mezz.jei.api.gui.builder.IRecipeLayoutBuilder;
import mezz.jei.api.gui.drawable.IDrawable;
import mezz.jei.api.gui.ingredient.IRecipeSlotsView;
import mezz.jei.api.recipe.*;
import mezz.jei.api.recipe.category.IRecipeCategory;
import mezz.jei.api.recipe.types.IRecipeType;
import mezz.jei.api.registration.*;
import mezz.jei.api.runtime.IJeiRuntime;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.GuiGraphicsExtractor;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.network.chat.Component;
import net.minecraft.resources.Identifier;
import net.minecraft.world.item.*;
import java.util.*;

@JeiPlugin
public final class LootJei implements IModPlugin {
    private static final IRecipeType<DropRecipe> TYPE = IRecipeType.create("lootproxy","mob_drops",DropRecipe.class);
    private static final org.slf4j.Logger LOG = org.slf4j.LoggerFactory.getLogger("lootproxy");
    private static IJeiRuntime runtime;
    private static List<DropRecipe> pending=List.of(), visible=List.of();
    private static final Map<DropRecipe,DropRecipe> known = new HashMap<>();
    public record DropRecipe(String table,String item,List<String> conditions) {}
    @Override public Identifier getPluginUid(){return Identifier.parse("lootproxy:jei");}
    @Override public void registerCategories(IRecipeCategoryRegistration r) {
        r.addRecipeCategories(new Category(r.getJeiHelpers().getGuiHelper().createDrawableItemStack(Items.ROTTEN_FLESH.getDefaultInstance())));
    }
    @Override public void registerRecipes(IRecipeRegistration r) {
        r.addRecipes(TYPE,pending);
        known.clear(); pending.forEach(x -> known.put(x,x)); visible=pending;
    }
    @Override public void onRuntimeAvailable(IJeiRuntime r) { runtime=r; publish(); }
    @Override public void onRuntimeUnavailable(){runtime=null;visible=List.of();known.clear();}
    static void replace(List<LootIndex.Page> pages) {
        pending=pages.stream().flatMap(p->p.drops().stream().map(d->new DropRecipe(p.table(),d.item(),d.conditions())))
            .filter(r->!stack(r.item()).isEmpty()).distinct().toList();
        publish();
    }
    private static void publish() {
        if(runtime==null)return;
        var manager=runtime.getRecipeManager();
        if(!visible.isEmpty()) manager.hideRecipes(TYPE,visible);
        var fresh=new ArrayList<DropRecipe>(); var restore=new ArrayList<DropRecipe>();
        for(var r:pending) {
            var old=known.get(r);
            if(old==null){known.put(r,r);fresh.add(r);}
            else restore.add(old);
        }
        if(!fresh.isEmpty()) manager.addRecipes(TYPE,fresh);
        if(!restore.isEmpty()) manager.unhideRecipes(TYPE,restore);
        var all=new ArrayList<>(fresh);all.addAll(restore);visible=List.copyOf(all);
        if (!visible.isEmpty()) LOG.info("Registered {} server drop pages in JEI",visible.size());
    }
    // Query JEI's real visible recipe index (also used by the isolated smoke driver).
    static IJeiRuntime smokeRuntime() { return runtime; }
    static boolean hasVisibleDrop(String table,String item) {
        if (runtime == null) return false;
        ItemStack output = stack(item);
        if (output.isEmpty()) return false;
        var focus = runtime.getJeiHelpers().getFocusFactory()
            .createFocus(RecipeIngredientRole.OUTPUT, VanillaTypes.ITEM_STACK, output);
        return runtime.getRecipeManager().createRecipeLookup(TYPE).limitFocus(List.of(focus)).get()
            .anyMatch(r -> r.table().equals(table) && r.item().equals(item));
    }
    static boolean hasMobUsage(String table,String item) {
        if (runtime == null) return false;
        ItemStack egg = stack("minecraft:" + mob(table) + "_spawn_egg");
        if (egg.isEmpty()) return false;
        var focus = runtime.getJeiHelpers().getFocusFactory()
            .createFocus(RecipeIngredientRole.INPUT, VanillaTypes.ITEM_STACK, egg);
        return runtime.getRecipeManager().createRecipeLookup(TYPE).limitFocus(List.of(focus)).get()
            .anyMatch(r -> r.table().equals(table) && r.item().equals(item));
    }
    private static ItemStack stack(String id) {
        try {
            var key=Identifier.parse(id);
            if(!BuiltInRegistries.ITEM.containsKey(key))return ItemStack.EMPTY;
            return BuiltInRegistries.ITEM.getValue(key).getDefaultInstance();
        } catch(RuntimeException e){return ItemStack.EMPTY;}
    }
    private static String mob(String table) {
        int slash=table.lastIndexOf('/');
        return slash>=0?table.substring(slash+1):table;
    }
    private record Category(IDrawable icon) implements IRecipeCategory<DropRecipe> {
        @Override public IRecipeType<DropRecipe> getRecipeType(){return TYPE;}
        @Override public Component getTitle(){return Component.literal("Server mob drops");}
        @Override public IDrawable getIcon(){return icon;}
        @Override public int getWidth(){return 160;}
        @Override public int getHeight(){return 72;}
        @Override public void setRecipe(IRecipeLayoutBuilder b,DropRecipe r,IFocusGroup focuses) {
            if(r.table().startsWith("minecraft:entities/")){
                ItemStack egg=stack("minecraft:"+mob(r.table())+"_spawn_egg");
                if(!egg.isEmpty()) b.addSlot(RecipeIngredientRole.INPUT,5,21).add(egg);
            }
            b.addSlot(RecipeIngredientRole.OUTPUT,133,21).add(stack(r.item()))
                .addRichTooltipCallback((slot,tooltip) -> {
                    tooltip.add(Component.literal("Server loot: " + r.table()));
                    tooltip.add(Component.literal("Possible base item; not an exact drop probability."));
                    int shown=0;
                    for(String note:r.conditions()) {
                        if(shown++>=8) { tooltip.add(Component.literal("More rules omitted"));break; }
                        for(int start=0;start<Math.min(note.length(),240);start+=80)
                            tooltip.add(Component.literal(note.substring(start,Math.min(start+80,note.length()))));
                    }
                });
        }
        @Override public void draw(DropRecipe r,IRecipeSlotsView slots,GuiGraphicsExtractor g,double mouseX,double mouseY){
            var font=Minecraft.getInstance().font;
            Component name=r.table().startsWith("minecraft:entities/")
                ? Component.translatable("entity.minecraft."+mob(r.table())) : Component.literal(mob(r.table()));
            g.text(font,name,5,4,0xFF202020,false);
            g.text(font,Component.literal("Possible drop"),31,24,0xFF202020,false);
            g.text(font,Component.literal(r.conditions().isEmpty()?"See server loot table":"Rules / conditions apply"),5,45,0xFF505050,false);
            g.text(font,Component.literal("Chance not calculated"),5,57,0xFF505050,false);
        }
    }
}
