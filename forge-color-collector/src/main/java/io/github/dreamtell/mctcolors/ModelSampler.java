package io.github.dreamtell.mctcolors;

import com.mojang.logging.LogUtils;
import java.util.Comparator;
import java.util.IdentityHashMap;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;
import net.minecraft.client.Minecraft;
import net.minecraft.client.multiplayer.ClientLevel;
import net.minecraft.client.renderer.block.model.BakedQuad;
import net.minecraft.client.renderer.texture.MissingTextureAtlasSprite;
import net.minecraft.client.renderer.texture.TextureAtlasSprite;
import net.minecraft.client.resources.model.BakedModel;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.util.RandomSource;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.RenderShape;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.block.state.properties.Property;
import net.minecraftforge.client.model.data.ModelData;
import net.minecraftforge.registries.ForgeRegistries;
import org.slf4j.Logger;

/** One export, restricted to the render thread and the atlas that was active at startup. */
final class ModelSampler {
    private static final Logger LOGGER = LogUtils.getLogger();
    private static final int MAX_VARIANTS = 15;
    final int total = ForgeRegistries.BLOCKS.getKeys().size();
    final Palette palette = new Palette(total);
    final ClientLevel level;
    private final Minecraft mc;
    private final BlockPos origin;
    private final Iterator<Block> blocks = ForgeRegistries.BLOCKS.iterator();
    private final Map<TextureAtlasSprite, Integer> cache = new IdentityHashMap<>();
    private List<BlockState> states = List.of();
    private BlockState base;
    private String id;
    private int next, limit, errors;
    int visited;

    ModelSampler(Minecraft mc) {
        this.mc = mc;
        level = mc.level;
        origin = mc.player.blockPosition();
    }

    /** Consume one state, reusing the registry's existing list even for huge state spaces. */
    boolean step() {
        boolean startBlock = next >= limit;
        if (startBlock && !blocks.hasNext()) return false;
        Block block = startBlock ? blocks.next() : null;
        try {
            BlockState state;
            if (startBlock) {
                visited++;
                id = String.valueOf(ForgeRegistries.BLOCKS.getKey(block));
                base = block.defaultBlockState();
                states = block.getStateDefinition().getPossibleStates();
                limit = states.size() > 1 ? Math.min(states.size(), MAX_VARIANTS) : 0;
                next = 0;
                state = base;
            } else {
                int index = (int) ((long) next++ * (states.size() - 1) / (limit - 1));
                state = states.get(index);
                if (state == base) return true;
            }
            if (!state.isAir() && state.getRenderShape() != RenderShape.INVISIBLE) {
                palette.add(id, sample(state), () -> stateKey(state));
            }
        } catch (RuntimeException | LinkageError error) {
            // Noisy or unsupported model implementations must not flood the log or abort other blocks.
            if (errors++ < 5) LOGGER.warn("MCT skipped a state of {}", id, error);
        }
        return true;
    }

    private static String stateKey(BlockState state) {
        return state.getProperties().stream().sorted(Comparator.comparing(Property::getName))
                .map(p -> property(state, p)).collect(Collectors.joining(","));
    }

    private static <T extends Comparable<T>> String property(BlockState state, Property<T> p) {
        return p.getName() + "=" + p.getName(state.getValue(p));
    }

    private int sample(BlockState state) {
        BakedModel model = mc.getBlockRenderer().getBlockModel(state);
        int rgb = top(state, model.getQuads(state, Direction.UP, RandomSource.create(0), ModelData.EMPTY, null));
        if (rgb >= 0) return rgb;
        // Unculled quads include the top of slabs, stairs and many custom models.
        List<BakedQuad> loose = model.getQuads(state, null, RandomSource.create(0), ModelData.EMPTY, null);
        rgb = top(state, loose);
        if (rgb >= 0) return rgb;
        // Plants often have diagonal faces only. Preserve their tint when available.
        for (int i = 0; i < Math.min(32, loose.size()); i++) {
            rgb = face(state, loose.get(i));
            if (rgb >= 0) return rgb;
        }
        return sprite(model.getParticleIcon(ModelData.EMPTY));
    }

    private int top(BlockState state, List<BakedQuad> quads) {
        int r = 0, g = 0, b = 0, count = 0;
        for (int i = 0; i < Math.min(32, quads.size()); i++) {
            BakedQuad quad = quads.get(i);
            if (quad.getDirection() != Direction.UP) continue;
            int rgb = face(state, quad);
            if (rgb < 0) continue;
            r += rgb >> 16;
            g += (rgb >> 8) & 255;
            b += rgb & 255;
            count++;
        }
        return count == 0 ? -1 : (r / count << 16) | (g / count << 8) | b / count;
    }

    private int face(BlockState state, BakedQuad quad) {
        int rgb = sprite(quad.getSprite());
        if (rgb < 0 || !quad.isTinted()) return rgb;
        try {
            int tint = mc.getBlockColors().getColor(state, level, origin, quad.getTintIndex());
            return Palette.tint(rgb, tint);
        } catch (RuntimeException | LinkageError unavailable) {
            // Some color providers require a real block entity at the location.
            return rgb;
        }
    }

    private int sprite(TextureAtlasSprite sprite) {
        if (sprite == null || MissingTextureAtlasSprite.getLocation().equals(sprite.contents().name())) return -1;
        Integer cached = cache.get(sprite);
        if (cached != null) return cached;
        int rgb = Palette.average(sprite.contents().width(), sprite.contents().height(),
                (x, y) -> sprite.getPixelRGBA(0, x, y));
        if (cache.size() >= 4096) cache.clear();
        cache.put(sprite, rgb);
        return rgb;
    }
}
