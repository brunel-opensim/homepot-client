"use strict";

const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

/**
 * Re-sign only the main macOS app bundle with the stable identifier requirement.
 *
 * electron-builder's `mac.requirements` option applies the same requirement to
 * every nested helper and framework, which fails verification because their
 * bundle identifiers differ from the app identifier. Running in `afterSign`
 * happens before the zip/DMG targets are built, so the published archives carry
 * the stable requirement while nested signatures stay untouched.
 */
module.exports = async function afterSign(context) {
  if (context.electronPlatformName !== "darwin") {
    return;
  }

  const appName = `${context.packager.appInfo.productFilename}.app`;
  const appPath = path.join(context.appOutDir, appName);
  if (!fs.existsSync(appPath)) {
    throw new Error(`macOS app bundle not found for afterSign: ${appPath}`);
  }

  const requirementsPath = path.join(
    __dirname,
    "..",
    "resources",
    "macos",
    "requirements.txt"
  );
  const requirement = fs.readFileSync(requirementsPath, "utf8").trim();
  if (!requirement) {
    throw new Error(`macOS requirements file is empty: ${requirementsPath}`);
  }

  execFileSync(
    "codesign",
    ["--force", "--sign", "-", "--requirements", `=${requirement}`, appPath],
    { stdio: "inherit" }
  );
  execFileSync(
    "codesign",
    ["--verify", "--deep", "--strict", "--verbose=2", appPath],
    { stdio: "inherit" }
  );
};
