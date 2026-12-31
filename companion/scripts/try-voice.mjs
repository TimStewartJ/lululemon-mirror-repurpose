// Has the real voice say some answers, writes each as a WAV file, and prints
// what was said and how soon its first sound was there. Nothing is played.
//
//   node scripts/try-voice.mjs DIR [--python PATH] [--models DIR] [--voice NAME] ["an answer" ...]
//
// Without the options, the companion's config says which Python and voice to
// use. An answer may have rows: "Two things on your list|9:00=Dentist|=Buy milk".

import fs from "node:fs";
import path from "node:path";
import { performance } from "node:perf_hooks";
import { parseArgs } from "node:util";
import { defaultPython, expandHome, loadConfig } from "../src/config.js";
import { spokenAnswer } from "../src/spoken.js";
import { createTts } from "../src/tts.js";
import { writeWav } from "../src/wav.js";

const { values: options, positionals } = parseArgs({
  options: { python: { type: "string" }, models: { type: "string" }, voice: { type: "string" } },
  allowPositionals: true,
});
const [folder, ...given] = positionals;
if (!folder) {
  console.log("Give the folder for the recordings: node scripts/try-voice.mjs DIR");
  process.exit(2);
}
const answers = given.length > 0 ? given : [
  "I'll remind you to take out the trash at 6:00 PM.",
  "Rain is likely on Thu, Dec 31, with a high of 54° and wind up to 15 mph.",
  "Good morning|Weather=Clear, 62° now. High 91°, no rain.|Today=Dentist 3:00 PM · Start dishwasher 9:00 PM +2 more|Missed=Water the plants, 2 hours ago",
];

let config = null;
try {
  config = loadConfig();
} catch {
  // Then the options, or what install.sh sets up, say where things are.
}
const stateDir = config?.stateDir ?? expandHome("~/.local/state/mirror-companion");
const tts = createTts({
  python: options.python ? expandHome(options.python) : config?.speech.python ?? defaultPython(stateDir),
  voice: options.voice ?? config?.speech.voice ?? "Everly",
  threads: config?.speech.threads ?? 2,
  modelsDir: options.models ? expandHome(options.models) : path.join(stateDir, "models", "voice"),
  log: (event, fields) => event !== "tts.stderr" && console.log(event, JSON.stringify(fields)),
});
tts.start();
while (!tts.health().ready) {
  if (!/loading/.test(tts.health().detail)) {
    console.log(tts.health().detail);
    await tts.stop();
    process.exit(1);
  }
  await new Promise((resolve) => setTimeout(resolve, 100));
}

fs.mkdirSync(folder, { recursive: true });
for (const [index, written] of answers.entries()) {
  const [reply, ...rows] = written.split("|");
  const details = rows.map((row) => ({ label: row.slice(0, row.indexOf("=")), text: row.slice(row.indexOf("=") + 1) }));
  const started = performance.now();
  const words = spokenAnswer({ reply, details });
  const { rate, sound } = tts.listen(tts.say(words));
  const pieces = [];
  let first = 0;
  for await (const piece of sound) {
    first ||= performance.now() - started;
    pieces.push(piece);
  }
  const pcm = Buffer.concat(pieces);
  const file = path.join(folder, `answer-${index + 1}.wav`);
  fs.writeFileSync(file, writeWav(new Int16Array(pcm.buffer.slice(pcm.byteOffset, pcm.byteOffset + pcm.length)), rate));
  console.log(`${file}: first sound after ${Math.round(first)} ms, all after ${Math.round(performance.now() - started)} ms, ${(pcm.length / 2 / rate).toFixed(1)} s long\n  ${words}`);
}
await tts.stop();