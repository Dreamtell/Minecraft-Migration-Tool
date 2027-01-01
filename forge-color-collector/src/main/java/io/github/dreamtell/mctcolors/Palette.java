package io.github.dreamtell.mctcolors;

import com.google.gson.stream.JsonWriter;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.HexFormat;
import java.util.Map;
import java.util.TreeMap;
import java.util.function.IntBinaryOperator;
import java.util.function.Supplier;
import java.util.regex.Pattern;

/** Contains only plain data so exporting never touches client objects off the render thread. */
final class Palette {
    private static final int MAX_COLORS = 150_000;
    private static final int MAX_BYTES = 16 * 1024 * 1024;
    private static final HexFormat HEX = HexFormat.of().withUpperCase();
    // A malformed third-party name must not invalidate the entire file in the editor.
    private static final Pattern BLOCK = Pattern.compile("[a-z0-9_.-]+:[a-z0-9_./-]+");
    private static final Pattern STATE = Pattern.compile("[a-z0-9_]+=[a-z0-9_.-]+(?:,[a-z0-9_]+=[a-z0-9_.-]+)*+");
    private final Map<String, Integer> defaults = new TreeMap<>();
    private final Map<String, Map<String, Integer>> variants = new TreeMap<>();
    private final int variantLimit;
    private int variantCount;

    Palette(int registeredBlocks) {
        // Leave room for every default, even when the first blocks have many states.
        variantLimit = Math.min(32_768, MAX_COLORS - registeredBlocks);
    }

    int size() {
        return defaults.size();
    }

    void add(String id, int rgb, Supplier<String> stateKey) {
        if (rgb < 0 || defaults.size() > MAX_COLORS || id.length() > 512 || !BLOCK.matcher(id).matches()) return;
        Integer base = defaults.putIfAbsent(id, rgb);
        if (base == null || base == rgb || variantCount >= variantLimit) return;
        String key = stateKey.get();
        if (key.length() > 2048 || !STATE.matcher(key).matches()) return;
        if (variants.computeIfAbsent(id, ignored -> new TreeMap<>()).put(key, rgb) == null) {
            variantCount++;
        }
    }

    // NativeImage.getPixelRGBA returns ABGR. Weight by opacity and cap work for HD textures.
    static int average(int width, int height, IntBinaryOperator pixel) {
        int cols = Math.min(32, width), rows = Math.min(32, height);
        int r = 0, g = 0, b = 0, weight = 0;
        for (int j = 0; j < rows; j++) {
            int y = (2 * j + 1) * height / (2 * rows);
            for (int i = 0; i < cols; i++) {
                int x = (2 * i + 1) * width / (2 * cols);
                int abgr = pixel.applyAsInt(x, y);
                int a = abgr >>> 24;
                r += (abgr & 255) * a;
                g += ((abgr >>> 8) & 255) * a;
                b += ((abgr >>> 16) & 255) * a;
                weight += a;
            }
        }
        return weight == 0 ? -1 : (r / weight << 16) | (g / weight << 8) | b / weight;
    }

    static int tint(int rgb, int color) {
        int r = (rgb >> 16) * ((color >> 16) & 255) / 255;
        int g = ((rgb >> 8) & 255) * ((color >> 8) & 255) / 255;
        int b = (rgb & 255) * (color & 255) / 255;
        return (r << 16) | (g << 8) | b;
    }

    void write(Path directory) throws IOException {
        if (defaults.isEmpty() || defaults.size() + variantCount > MAX_COLORS) {
            throw new IOException("Empty or oversized MCT palette");
        }
        Path temp = Files.createTempFile(directory, ".mct-colors-", ".tmp");
        try {
            try (JsonWriter out = new JsonWriter(Files.newBufferedWriter(temp))) {
                out.beginObject().name("format").value(1).name("minecraft").value("1.20.1");
                out.name("colors").beginObject();
                for (var block : defaults.entrySet()) {
                    String base = "#" + HEX.toHexDigits(block.getValue(), 6);
                    out.name(block.getKey());
                    var states = variants.get(block.getKey());
                    if (states == null) {
                        out.value(base);
                    } else {
                        out.beginObject().name("default").value(base).name("states").beginObject();
                        for (var state : states.entrySet()) {
                            out.name(state.getKey()).value("#" + HEX.toHexDigits(state.getValue(), 6));
                        }
                        out.endObject().endObject();
                    }
                }
                out.endObject().endObject();
            }
            if (Files.size(temp) > MAX_BYTES) throw new IOException("Palette exceeds 16 MiB");
            Files.move(temp, directory.resolve("mct-colors.json"),
                    StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } finally {
            Files.deleteIfExists(temp);
        }
    }
}
