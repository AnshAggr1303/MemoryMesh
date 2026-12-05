import path from "node:path";
import { fileURLToPath } from "node:url";

// The repo root is the Turbopack root so the page can import eval/results_multiseed.json.
const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");

/** @type {import('next').NextConfig} */
// devIndicators off: the dev badge sat on top of the graph legend.
export default { reactStrictMode: true, turbopack: { root }, devIndicators: false };
