import com.garmin.connectiq.common.manifest.Product;
import com.garmin.connectiq.common.manifest.ProductManifestWriter;
import com.garmin.connectiq.common.signing.KeyUtils;
import com.garmin.connectiq.common.signing.SigningUtils.SignatureType;
import com.garmin.connectiq.common.signing.VerifyingUtils;
import com.garmin.monkeybrains.compiler2.packager.IqPackager;
import com.garmin.monkeybrains.compiler2.packager.IqPackager.AppFiles;
import java.math.BigInteger;
import java.nio.file.*;
import java.security.*;
import java.security.interfaces.RSAPrivateCrtKey;
import java.security.spec.RSAPublicKeySpec;
import java.util.*;
import javax.xml.parsers.DocumentBuilderFactory;
import org.w3c.dom.Element;

/** One signed package in the SDK's original target order, independent of completion order. */
public final class MergeIq {
    static final String NS = "http://www.garmin.com/xml/connectiq";

    static void require(boolean ok, String message) {
        if (!ok) throw new IllegalStateException(message);
    }

    static AppFiles load(Path dir, String part) throws Exception {
        var paths = new Properties();
        try (var in = Files.newInputStream(dir.resolve("files.properties"))) {
            paths.load(in);
        }
        var icons = new LinkedHashSet<String>();
        for (int i = 0; paths.containsKey("icon." + i); i++) icons.add(paths.getProperty("icon." + i));
        for (String key : paths.stringPropertyNames()) {
            Path file = Path.of(paths.getProperty(key)).toRealPath();
            require(file.startsWith(dir.toRealPath()) && Files.isRegularFile(file), "Invalid payload " + file);
        }
        var files = new AppFiles(paths.getProperty("program"), paths.getProperty("debug"),
                paths.getProperty("settings"), paths.getProperty("fit"), paths.getProperty("complications"), icons);
        require(Files.isSameFile(dir.resolve(part + ".prg"), Path.of(files.getPrgFile())),
                "Program does not match target " + part);
        return files;
    }

    static void signProduct(Product product, AppFiles files, RSAPrivateCrtKey key) throws Exception {
        var sig = VerifyingUtils.getVerifiedDeveloperSignature(Path.of(files.getPrgFile()).toFile());
        require(sig != null && new BigInteger(1, sig.getModulusBytes()).equals(key.getModulus())
                && BigInteger.valueOf(sig.getExponentAsInt()).equals(key.getPublicExponent()),
                "Program verification failed for " + product.getPartNumber());
        product.setSignature(sig.getSignatureBytes(), SignatureType.CIQ_SHA1_ALGORITHM);
        product.setSignature(sig.getSignature2Bytes(), SignatureType.CIQ_SHA256_ALGORITHM);
    }

    static void build(CompilerWorker worker, String keyPath, String name) throws Exception {
        var key = KeyUtils.getPrivateKey(keyPath);
        var manifest = worker.readProducts();
        var ordered = new LinkedHashMap<String, AppFiles>();
        for (Product product : manifest.getProducts()) {
            String id = product.getPartNumber();
            var files = load(worker.root.resolve(id), id);
            require(ordered.put(id, files) == null, "Duplicate target " + id);
            signProduct(product, files, key);
        }
        Path xml = worker.root.resolve("signed.xml");
        try (var out = Files.newOutputStream(xml)) {
            new ProductManifestWriter(out).save(manifest);
        }
        var warnings = IqPackager.packageApp(name, worker.root.toString(), xml.toString(),
                ordered.values().toArray(AppFiles[]::new), worker.api().getVersion().toString(),
                key, worker.devices);
        warnings.forEach(System.err::println);
        var pub = KeyFactory.getInstance("RSA").generatePublic(
                new RSAPublicKeySpec(key.getModulus(), key.getPublicExponent()));
        verify(worker.root, name, pub, manifest.getProducts(), ordered);
        System.out.println("Verified signed manifest and payloads for " + ordered.size() + " hardware targets.");
    }

    static void optional(Map<Path, Path> payloads, Element product, String attr, Path folder, String source) {
        if (source == null) {
            require(!product.hasAttribute(attr), "Unexpected " + attr);
            return;
        }
        Path file = Path.of(source);
        require(product.getAttribute(attr).equals(folder + "/" + file.getFileName()), "Invalid " + attr);
        payloads.put(folder.resolve(file.getFileName()), file);
    }

    static void verify(Path root, String name, PublicKey pub, List<Product> products,
                       Map<String, AppFiles> files) throws Exception {
        Path out = Files.createDirectory(root.resolve("unpacked"));
        IqPackager.unpackageApp(root.resolve(name + ".iq").toFile(), out.toFile());
        require(Arrays.equals(pub.getEncoded(), Files.readAllBytes(out.resolve("dev_key.pub"))),
                "Different developer key");
        var sig = Signature.getInstance("SHA256withRSA");
        sig.initVerify(pub);
        sig.update(Files.readAllBytes(out.resolve("manifest.xml")));
        require(sig.verify(Files.readAllBytes(out.resolve("manifest.sig2"))), "Bad manifest signature");
        require(Files.mismatch(root.resolve("signed.xml"), out.resolve("manifest.xml")) == -1,
                "Packaged manifest differs from packager output");
        var factory = DocumentBuilderFactory.newInstance();
        factory.setNamespaceAware(true);
        factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
        var doc = factory.newDocumentBuilder().parse(out.resolve("manifest.xml").toFile());
        var entries = doc.getElementsByTagNameNS(NS, "product");
        require(entries.getLength() == products.size(), "Target count changed");
        var payloads = new HashMap<Path, Path>();
        var hex = HexFormat.of().withUpperCase();
        for (int i = 0; i < entries.getLength(); i++) {
            var entry = (Element) entries.item(i);
            Product product = products.get(i);
            String id = product.getPartNumber();
            require(id.equals(entry.getAttribute("partNumber"))
                    && entry.getAttribute("filename").equals(id + "/" + name + ".prg")
                    && hex.formatHex(product.getSignature(SignatureType.CIQ_SHA1_ALGORITHM)).equals(entry.getAttribute("sig"))
                    && hex.formatHex(product.getSignature(SignatureType.CIQ_SHA256_ALGORITHM)).equals(entry.getAttribute("sig2")),
                    "Mismatched product or signature " + id);
            Path folder = Path.of(id);
            AppFiles source = files.get(id);
            payloads.put(folder.resolve(name + ".prg"), Path.of(source.getPrgFile()));
            payloads.put(folder.resolve("debug.xml"), Path.of(source.getDebugXmlFile()));
            optional(payloads, entry, "settings", folder, source.getSettingsJsonFile());
            optional(payloads, entry, "fitContributions", folder, source.getFitJsonFile());
            optional(payloads, entry, "complications", folder, source.getComplicationsFile());
            if (source.getFitJsonFile() != null) {
                payloads.putIfAbsent(Path.of("fit_contributions.json"), Path.of(source.getFitJsonFile()));
            }
            for (String icon : source.getComplicationIcons()) {
                Path file = Path.of(icon);
                payloads.put(folder.resolve(file.getFileName()), file);
            }
        }
        var metadata = Set.of(Path.of("manifest.xml"), Path.of("manifest.sig2"), Path.of("dev_key.pub"));
        try (var tree = Files.walk(out)) {
            for (Path file : tree.filter(Files::isRegularFile).toList()) {
                Path rel = out.relativize(file);
                if (metadata.contains(rel)) continue;
                Path before = payloads.remove(rel);
                require(before != null && Files.mismatch(before, file) == -1, "Payload changed " + rel);
            }
        }
        require(payloads.isEmpty(), "Missing payloads " + payloads.keySet());
    }
}
