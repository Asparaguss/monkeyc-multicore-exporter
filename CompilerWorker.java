import com.garmin.connectiq.common.debug.ApiDb;
import com.garmin.connectiq.common.debug.DebugXml;
import com.garmin.connectiq.common.debug.DebugXmlReader;
import com.garmin.connectiq.common.devices.ConnectIQVersion;
import com.garmin.connectiq.common.manifest.*;
import com.garmin.connectiq.common.signing.KeyUtils;
import com.garmin.monkeybrains.CompilerInfo;
import com.garmin.monkeybrains.Monkeybrains;
import com.garmin.monkeybrains.MonkeybrainsContext;
import com.garmin.monkeybrains.compiler2.Compiler2;
import com.garmin.monkeybrains.compiler2.Optimizer;
import com.garmin.monkeybrains.compiler2.packager.IqPackager.AppFiles;
import com.garmin.monkeybrains.devices.DeviceManager;
import com.garmin.monkeybrains.jungle.JungleManager;
import com.garmin.monkeybrains.jungle.StringValue;
import java.io.File;
import java.io.PrintStream;
import java.nio.file.*;
import java.util.*;
import org.apache.commons.cli.Options;

/** The SDK compiler has process-global state. Each worker compiles one part at a time. */
public final class CompilerWorker {
    final Path root;
    final Path bin = Monkeybrains.getSdkPath().toPath();
    final DeviceManager devices;
    final CompilerInfo compiler;
    final PermissionManager permissions;
    final ActivityFilterManager activities;
    final List<File> jungles;

    CompilerWorker(Path root, String files) throws Exception {
        this.root = root;
        try (var in = Files.newInputStream(bin.resolve("compilerInfo.xml"))) {
            compiler = CompilerInfo.getInstance(in);
        }
        try (var in = Files.newInputStream(bin.resolve("projectInfo.xml"))) {
            permissions = PermissionManager.instance(in);
        }
        try (var in = Files.newInputStream(bin.resolve("projectInfo.xml"))) {
            activities = ActivityFilterManager.instance(in);
        }
        devices = Monkeybrains.loadDeviceManager(null, false);
        jungles = Monkeybrains.processJungleFiles(files, devices);
    }

    static void validate(JungleManager jungle) {
        for (var error : jungle.getErrors()) error.print(System.err);
        if (!jungle.getErrors().isEmpty() || jungle.getManifestFile() == null) {
            throw new IllegalArgumentException("Invalid Jungle or missing project.manifest");
        }
    }

    static void collect(Set<String> paths, List<StringValue> files) {
        if (files == null) return;
        for (StringValue path : files) paths.add(path.toString());
    }

    // Keep absolute paths and qualifier resolution intact for multi-Jungle projects.
    // The launcher checks these inputs for concurrent changes before publishing.
    void saveInputs(JungleManager jungle, Set<String> models) throws Exception {
        var paths = new TreeSet<String>();
        paths.add(jungle.getManifestFile().getAbsolutePath());
        for (File file : jungles) paths.add(file.getAbsolutePath());
        for (String model : models) {
            var target = jungle.evaluateDevice(model);
            validate(jungle);
            collect(paths, target.getSourcePath());
            collect(paths, target.getResourcePath());
            collect(paths, target.getPersonalityPath());
            collect(paths, target.getBarrelPath());
            for (String language : target.getLanguageResourcesProperties().keySet()) {
                collect(paths, target.getSingleLanguageResources(language));
            }
        }
        Files.write(root.resolve("inputs.txt"), paths);
    }

    // Use the SDK's own app-type, API-level, language and barrel filters. Only this
    // preparation step needs a private API. export.py checks the exact JAR first.
    void prepare() throws Exception {
        var jungle = new JungleManager(devices, jungles);
        validate(jungle);
        var manifest = Files.copy(jungle.getManifestFile().toPath(), root.resolve("manifest.xml"));
        jungle.processJungles(false);
        validate(jungle);
        var constructor = Monkeybrains.class.getDeclaredConstructor(
                String[].class, String.class, Options.class, PrintStream.class, PrintStream.class);
        constructor.setAccessible(true);
        var driver = constructor.newInstance(new String[0], "monkeyc", Monkeybrains.OPTIONS,
                System.out, System.err);
        var expand = Monkeybrains.class.getDeclaredMethod("prepareManifestFile",
                JungleManager.class, File.class, DeviceManager.class, PermissionManager.class,
                boolean.class, ConnectIQVersion.class);
        expand.setAccessible(true);
        expand.invoke(driver, jungle, manifest.toFile(), devices, permissions, true, compiler.getMaxApiLevel());
        var ids = new HashSet<String>();
        var parts = new HashSet<String>();
        for (Product product : readProducts().getProducts()) {
            String part = product.getPartNumber();
            if (!part.matches("[a-zA-Z0-9_-]+") || !parts.add(part)
                    || !devices.getDevice(product.getId()).getPartNumbers().containsKey(part)) {
                throw new IllegalArgumentException("Invalid or duplicate hardware target " + part);
            }
            ids.add(product.getId());
        }
        if (parts.isEmpty()) throw new IllegalArgumentException("No exportable hardware targets");
        saveInputs(jungle, ids);
        Files.writeString(root.resolve("count"), ids.size() + " " + parts.size());
    }

    ProductManifestFile readProducts() throws Exception {
        try (var in = Files.newInputStream(root.resolve("manifest.xml"))) {
            return (ProductManifestFile) new ProductManifestReader(in, devices.getDevices()).read();
        }
    }

    ApiDb api() throws Exception {
        try (var in = Files.newInputStream(bin.resolve("api.db"))) {
            return new ApiDb(in);
        }
    }

    static void remember(Properties paths, String key, String path) {
        if (path != null) paths.setProperty(key, path);
    }

    // Keep the SDK's precise payload selection, including optional complication icons.
    static void saveFiles(Path dir, AppFiles files) throws Exception {
        var paths = new Properties();
        remember(paths, "program", files.getPrgFile());
        remember(paths, "debug", files.getDebugXmlFile());
        remember(paths, "settings", files.getSettingsJsonFile());
        remember(paths, "fit", files.getFitJsonFile());
        remember(paths, "complications", files.getComplicationsFile());
        if (files.getComplicationIcons() != null) {
            int index = 0;
            for (String icon : files.getComplicationIcons()) remember(paths, "icon." + index++, icon);
        }
        try (var out = Files.newOutputStream(dir.resolve("files.properties"))) {
            paths.store(out, null);
        }
    }

    void compile(String keyPath, String typeCheck, String optimization) throws Exception {
        var key = KeyUtils.getPrivateKey(keyPath);
        var api = api();
        var reader = new DebugXmlReader();
        DebugXml debug;
        try (var in = Files.newInputStream(bin.resolve("api.debug.xml"))) {
            debug = reader.readDebugXml(in);
        }
        for (var product : readProducts().getProducts()) {
            String part = product.getPartNumber();
            Path dir = root.resolve(part);
            // Creating the directory is an atomic claim shared by all workers.
            try {
                Files.createDirectory(dir);
            } catch (FileAlreadyExistsException claimed) {
                continue;
            }
            long start = System.nanoTime();
            var jungle = new JungleManager(devices, jungles);
            validate(jungle);
            var level = typeCheck.equals("auto") ? jungle.getTypeCheckLevel()
                    : Compiler2.TypeCheckLevel.valueOf(Integer.parseInt(typeCheck));
            if (level == Compiler2.TypeCheckLevel.INVALID) level = Compiler2.TypeCheckLevel.GRADUAL;
            var config = optimization.equals("auto") ? jungle.getOptimizationConfig()
                    : Optimizer.parseConfiguration(optimization);
            if (config == null) config = Optimizer.DEFAULT_RELEASE_OPTIMIZATION_CONFIG;
            // Same export-only flags and parameter order as Monkeybrains.compileApplication
            // in the pinned SDK. This constructor's booleans differ from the CLI order.
            var context = new MonkeybrainsContext(api, debug, bin.resolve("api.mir").toFile(),
                    devices, permissions, activities, jungle, root.resolve("manifest.xml").toString(),
                    dir.resolve(part + ".prg").toString(), key, level, config,
                    devices.getDevice(product.getId()), part, product.getLanguages(), new ArrayList<>(),
                    true, Compiler2.TestType.NONE, true, false, false, false, false, false,
                    null, compiler.getVersion());
            var target = new Compiler2(context, null);
            if (!target.importApi() || !target.buildProject()
                    || !target.assembleProject(System.err) || !target.writePrg()) {
                target.printErrors(System.err);
                throw new IllegalStateException("Compilation failed for " + product.getId() + "/" + part);
            }
            saveFiles(dir, target.getAppFiles());
            System.out.printf(Locale.ROOT, "Built %s %s in %.2fs%n",
                    product.getId(), part, (System.nanoTime() - start) / 1e9);
        }
    }

    public static void main(String[] args) throws Exception {
        var worker = new CompilerWorker(Path.of(args[1]), args[2]);
        switch (args[0]) {
            case "plan" -> worker.prepare();
            case "compile" -> worker.compile(args[3], args[4], args[5]);
            case "package" -> MergeIq.build(worker, args[3], args[4]);
            default -> throw new IllegalArgumentException("Unknown build stage");
        }
    }
}
