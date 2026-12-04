import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { build, context } from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, "..");
const distDir = path.join(rootDir, "dist");
const pkgDir = path.join(rootDir, "packages");
const shouldPackage = process.argv.includes("--package");
const isWatch = process.argv.includes("--watch");

const TARGETS = [
  {
    name: "chrome",
    manifestSrc: path.join(rootDir, "manifests", "chromium", "manifest.json"),
    format: "esm",
  },
  {
    name: "edge",
    manifestSrc: path.join(rootDir, "manifests", "chromium", "manifest.json"),
    format: "esm",
  },
  {
    name: "brave",
    manifestSrc: path.join(rootDir, "manifests", "chromium", "manifest.json"),
    format: "esm",
  },
  {
    name: "firefox",
    manifestSrc: path.join(rootDir, "manifests", "firefox", "manifest.json"),
    format: "iife",
  },
];

function copyDir(src, dst) {
  fs.mkdirSync(dst, { recursive: true });
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    const s = path.join(src, entry.name);
    const d = path.join(dst, entry.name);
    if (entry.isDirectory()) copyDir(s, d);
    else fs.copyFileSync(s, d);
  }
}

function copyStaticAssets(target, outDir) {
  fs.copyFileSync(target.manifestSrc, path.join(outDir, "manifest.json"));
  copyDir(path.join(rootDir, "assets"), path.join(outDir, "assets"));
  fs.mkdirSync(path.join(outDir, "popup"), { recursive: true });
  fs.mkdirSync(path.join(outDir, "options"), { recursive: true });
  fs.copyFileSync(
    path.join(rootDir, "src", "popup", "popup.html"),
    path.join(outDir, "popup", "popup.html")
  );
  fs.copyFileSync(
    path.join(rootDir, "src", "popup", "popup.css"),
    path.join(outDir, "popup", "popup.css")
  );
  fs.copyFileSync(
    path.join(rootDir, "src", "options", "options.html"),
    path.join(outDir, "options", "options.html")
  );
  fs.copyFileSync(
    path.join(rootDir, "src", "options", "options.css"),
    path.join(outDir, "options", "options.css")
  );
}

function zipFolder(sourceDir, outZip) {
  fs.mkdirSync(path.dirname(outZip), { recursive: true });
  if (fs.existsSync(outZip)) fs.unlinkSync(outZip);
  const pyCode = [
    "import pathlib, zipfile, sys",
    "src = pathlib.Path(sys.argv[1])",
    "out = pathlib.Path(sys.argv[2])",
    "with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zf:",
    "    for p in sorted(src.rglob('*')):",
    "        if p.is_file():",
    "            zf.write(p, p.relative_to(src))",
  ].join("\n");
  const repoRoot = path.resolve(rootDir, "..");
  const venvPy = path.join(repoRoot, "desktop", ".venv", "Scripts", "python.exe");
  const pyExe = fs.existsSync(venvPy) ? venvPy : "python";
  execFileSync(pyExe, ["-c", pyCode, sourceDir, outZip], { stdio: "inherit" });
}

function buildOptionsForTarget(target, outDir) {
  return {
    entryPoints: {
      background: path.join(rootDir, "src", "background", "index.ts"),
      "popup/popup": path.join(rootDir, "src", "popup", "popup.ts"),
      "options/options": path.join(rootDir, "src", "options", "options.ts"),
    },
    outdir: outDir,
    bundle: true,
    format: target.format,
    platform: "browser",
    target: ["chrome114", "edge114", "firefox109"],
    sourcemap: isWatch ? "inline" : false,
    minify: !isWatch,
  };
}

async function run() {
  if (isWatch) {
    for (const target of TARGETS) {
      const outDir = path.join(distDir, target.name);
      fs.mkdirSync(outDir, { recursive: true });
      copyStaticAssets(target, outDir);
      const ctx = await context(buildOptionsForTarget(target, outDir));
      await ctx.watch();
      console.log(`[watch] Watching ${target.name} -> ${outDir}`);
    }

    const staticDirs = [
      path.join(rootDir, "src", "popup"),
      path.join(rootDir, "src", "options"),
      path.join(rootDir, "manifests"),
      path.join(rootDir, "assets"),
    ];
    for (const dir of staticDirs) {
      fs.watch(dir, { recursive: true }, (_event, filename) => {
        if (!filename || filename.endsWith(".ts")) return;
        for (const target of TARGETS) {
          copyStaticAssets(target, path.join(distDir, target.name));
        }
        console.log(`[watch] Synced static asset change: ${filename}`);
      });
    }
    console.log("[watch] Extension watch server active. Press Ctrl+C to stop.");
    return;
  }

  for (const target of TARGETS) {
    const outDir = path.join(distDir, target.name);
    fs.rmSync(outDir, { recursive: true, force: true });
    fs.mkdirSync(outDir, { recursive: true });

    await build(buildOptionsForTarget(target, outDir));
    copyStaticAssets(target, outDir);

    if (shouldPackage) {
      const ext = target.name === "firefox" ? "xpi" : "zip";
      const archivePath = path.join(pkgDir, `fluxdm-${target.name}.${ext}`);
      zipFolder(outDir, archivePath);
      console.log(`Packaged ${target.name} -> ${archivePath}`);
    } else {
      console.log(`Built ${target.name} -> ${outDir}`);
    }
  }
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
