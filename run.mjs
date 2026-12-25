import { PGlite } from "@electric-sql/pglite";
import fs from "node:fs";
const db = new PGlite();
for (const f of process.argv.slice(2)) {
  try {
    const results = await db.exec(fs.readFileSync(f, "utf8"));
    for (const result of results ?? []) {
      for (const row of result.rows ?? []) console.log(row);
    }
    console.log("OK", f);
  }
  catch (e) { console.log("ERROR", f, "->", e.message, e.where ?? "", e.position ?? ""); process.exit(1); }
}
await db.close();
