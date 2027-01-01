package io.github.dreamtell.mctcolors;

import com.mojang.logging.LogUtils;
import java.io.IOException;
import java.nio.file.Path;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import net.minecraft.client.Minecraft;
import net.minecraft.commands.Commands;
import net.minecraft.network.chat.Component;
import net.minecraftforge.api.distmarker.Dist;
import net.minecraftforge.client.event.RegisterClientCommandsEvent;
import net.minecraftforge.event.TickEvent;
import net.minecraftforge.eventbus.api.SubscribeEvent;
import net.minecraftforge.fml.common.Mod;
import org.slf4j.Logger;

@Mod("mctcolors")
public final class MctColors {
    @Mod.EventBusSubscriber(modid = "mctcolors", value = Dist.CLIENT, bus = Mod.EventBusSubscriber.Bus.FORGE)
    public static final class Client {
        private static final Logger LOGGER = LogUtils.getLogger();
        private static ModelSampler job;
        private static boolean writing;
        private static long lastProgress;

        @SubscribeEvent
        public static void register(RegisterClientCommandsEvent event) {
            event.getDispatcher().register(Commands.literal("mctcolors").executes(context -> {
                Minecraft mc = Minecraft.getInstance();
                if (mc.level == null || mc.player == null) return 0;
                if (job != null || writing) {
                    message(false, "busy");
                    return 0;
                }
                job = new ModelSampler(mc);
                lastProgress = System.nanoTime();
                message(false, "start", job.total);
                return 1;
            }));
        }

        @SubscribeEvent
        public static void render(TickEvent.RenderTickEvent event) {
            if (event.phase != TickEvent.Phase.END || job == null) return;
            Minecraft mc = Minecraft.getInstance();
            if (job.level != mc.level || mc.player == null || mc.getOverlay() != null) {
                job = null;
                message(false, "cancelled");
                return;
            }
            long start = System.nanoTime();
            try {
                for (int i = 0; i < 32 && System.nanoTime() - start < 1_500_000L; i++) {
                    if (!job.step()) {
                        Palette result = job.palette;
                        int skipped = job.visited - result.size();
                        job = null;
                        export(mc, result, skipped);
                        return;
                    }
                }
            } catch (RuntimeException | LinkageError error) {
                job = null;
                writing = false;
                LOGGER.error("MCT block sampling failed", error);
                message(false, "failed");
                return;
            }
            if (start - lastProgress >= 2_000_000_000L) {
                message(true, "progress", job.visited, job.total);
                lastProgress = start;
            }
        }

        private static void export(Minecraft mc, Palette palette, int skipped) {
            Path directory = mc.gameDirectory.toPath();
            writing = true;
            CompletableFuture.runAsync(() -> {
                try {
                    palette.write(directory);
                } catch (IOException error) {
                    throw new CompletionException(error);
                }
            }).whenCompleteAsync((ignored, error) -> {
                writing = false;
                if (error == null) {
                    message(false, "done", palette.size(), skipped);
                } else {
                    LOGGER.error("Could not write mct-colors.json", error);
                    message(false, "failed");
                }
            }, mc);
        }

        private static void message(boolean overlay, String key, Object... args) {
            var player = Minecraft.getInstance().player;
            if (player != null) player.displayClientMessage(Component.translatable("mctcolors." + key, args), overlay);
        }
    }
}
