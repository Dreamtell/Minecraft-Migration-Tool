package io.github.dreamtell.mctcolors;

import com.google.gson.JsonParser;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

/** Headless checks for both the development classes and the remapped jar. */
public final class PaletteTest {
    private static void check(boolean value) {
        if (!value) throw new AssertionError();
    }

    public static void main(String[] args) throws IOException {
        check(Palette.average(1, 1, (x, y) -> 0x00FF00FF) == -1);
        check(Palette.average(1, 1, (x, y) -> 0xFF000000) == 0);
        int[] pixels = {0xFF0000FF, 0x7FFF0000, 0x0000FF00};
        check(Palette.average(3, 1, (x, y) -> pixels[x]) == 0xAA0054);
        int[] reads = {0};
        check(Palette.average(8192, 8192, (x, y) -> {
            reads[0]++;
            return 0xFF123456;
        }) == 0x563412 && reads[0] == 1024);
        check(Palette.tint(0xFF8040, 0x80FF80) == 0x808020);
        check(Palette.tint(0x002244, -1) == 0x002244);

        Path dir = Files.createTempDirectory("mctcolors-test-");
        Path file = dir.resolve("mct-colors.json");
        try {
            Palette p = new Palette(3);
            p.add("mct:empty", -1, () -> "");
            p.add("invalid", 0xFF0000, () -> "");
            p.add("mct:plain", 0x000017, () -> "");
            p.add("mct:wood", 0x123ABC, () -> "");
            p.add("mct:wood", 0x123ABC, () -> { throw new AssertionError("repeated color"); });
            p.add("mct:wood", 0xFEDCBA, () -> "axis=x,waterlogged=false");
            p.add("mct:wood", 0x009900, () -> "broken");
            check(p.size() == 2);
            Files.writeString(file, "old");
            p.write(dir);
            String json = Files.readString(file);
            var root = JsonParser.parseString(json).getAsJsonObject();
            check(root.get("format").getAsInt() == 1 && root.get("minecraft").getAsString().equals("1.20.1"));
            var colors = root.getAsJsonObject("colors");
            check(colors.size() == 2 && colors.get("mct:plain").getAsString().equals("#000017"));
            var wood = colors.getAsJsonObject("mct:wood");
            check(wood.get("default").getAsString().equals("#123ABC"));
            var states = wood.getAsJsonObject("states");
            check(states.size() == 1 && states.get("axis=x,waterlogged=false").getAsString().equals("#FEDCBA"));
            try {
                new Palette(0).write(dir);
                throw new AssertionError("empty export replaced old data");
            } catch (IOException expected) {
                check(Files.readString(file).equals(json));
            }
            Palette full = new Palette(150_000);
            full.add("mct:wood", 0, () -> "");
            full.add("mct:wood", 1, () -> { throw new AssertionError("exceeded variant budget"); });
            System.out.println(json);
        } finally {
            Files.deleteIfExists(file);
            Files.delete(dir);
        }
    }
}
