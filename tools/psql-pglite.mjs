#!/usr/bin/env node
import { PGlite } from "@electric-sql/pglite";
import fs from "node:fs";
import path from "node:path";

const dir = process.env.PGLITE_DIR;
if (!dir) { console.error("PGLITE_DIR no está definido"); process.exit(1); }
const args = process.argv.slice(2);
const ci = args.indexOf("-c");
if (ci < 0 || !args[ci + 1]) { console.error("se requiere -c <sql>"); process.exit(1); }
const lock = path.resolve(dir) + ".lock";
fs.mkdirSync(path.dirname(lock), { recursive: true });
let locked = false;
for (let i = 0; i < 3000; i++) {
  try { fs.mkdirSync(lock); locked = true; break; }
  catch (e) { if (e.code !== "EEXIST") throw e; Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 10); }
}
if (!locked) { console.error("timeout esperando candado PGlite"); process.exit(1); }
let db;
try {
  db = new PGlite(dir);
  const results = await db.exec(args[ci + 1]);
  const row = results?.[0]?.rows?.[0];
  const value = row ? row[Object.keys(row)[0]] : null;
  if (value !== null && value !== undefined) process.stdout.write(typeof value === "string" ? value : String(value));
  await db.close();
} catch (e) {
  console.error(e.message);
  process.exitCode = 1;
  try { await db?.close(); } catch {}
} finally {
  fs.rmSync(lock, { recursive: true, force: true });
}
