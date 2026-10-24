// Convert Drecq's supplied source catalogs into a static, dependency-free file.
import { writeFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";

const [sourceRoot, outputPath] = process.argv.slice(2);
if (!sourceRoot || !outputPath) {
  throw new Error("usage: node scripts/port_hd2_catalog.mjs SOURCE_ROOT OUTPUT_JSON");
}

const load = (relativePath) => import(pathToFileURL(`${sourceRoot}/${relativePath}`).href);
const armor = await load("src/lib/hub/armor.js");
const weapons = await load("src/lib/hub/weapons.js");
const destroyer = await load("src/lib/hub/destroyer.js");
const images = await load("src/lib/hub/images.js");

const payload = {
  provenance: "Drecq - observant-hell-diver-deck.zip",
  armor: armor.ARMOR.map((item) => ({
    ...item,
    passiveDescription: armor.PASSIVES[item.passive] || "",
    image: images.armorImage(item),
  })),
  helmets: armor.HELMETS.map((item) => ({ ...item, image: images.helmetImage(item) })),
  weapons: weapons.WEAPONS.map((item) => ({ ...item, image: images.weaponImage(item) })),
  throwables: weapons.THROWABLES.map((item) => ({ ...item, image: images.throwableImage(item) })),
  capes: weapons.CAPES.map((item) => ({ ...item, image: images.capeImage(item) })),
  modules: destroyer.MODULES,
};
await writeFile(outputPath, `${JSON.stringify(payload)}\n`, { mode: 0o644 });
