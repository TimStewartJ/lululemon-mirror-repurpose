import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { createTts } from "../src/tts.js";
import { fakeClock, until } from "./fakes/clock.js";
import { speech } from "./fakes/stt.js";
import { startCompanion, temporaryDirectory } from "./helpers.js";

// A stand-in for tts_worker.py that speaks the same lines, written in
// JavaScript so that the tests need no Python. Its "voice" argument picks how
// it behaves. A text of "a b c" is said as three pieces; "wait" waits for ever.
const WORKER = `
import fs from "node:fs";
import path from "node:path";
import readline from "node:readline";
const [behaviour] = process.argv.slice(2);
const folder = process.env.HF_HOME;
const write = (message) => process.stdout.write(JSON.stringify(message) + "\\n");
const marker = path.join(folder, "started-before");
const firstStart = !fs.existsSync(marker);
fs.appendFileSync(marker, "x");
if (behaviour === "missing") {
  write({ event: "fatal", missing: true, detail: "No voice is installed (No module named 'ptts')." });
  process.exit(1);
}
if (behaviour === "crash-first" && firstStart) process.exit(3);
const voices = process.argv[4].split(",").filter((name) => name !== "Hugh");
write({ event: "ready", rate: 24000, voices, loadMs: 5 });
readline.createInterface({ input: process.stdin }).on("line", (line) => {
  fs.appendFileSync(path.join(folder, "asked"), line + "\\n");
  const { id, text } = JSON.parse(line);
  if (text === undefined) return;
  if (text === "broken") return write({ id, error: "no such sound" });
  for (const piece of text.split(" ")) {
    if (piece === "wait") return;
    if (piece === "die") process.exit(4);
    write({ id, pcm: Buffer.from(piece).toString("base64") });
  }
  write({ id, end: true, firstMs: 1, ms: 2 });
});
`;

async function startTts(t, behaviour = "ok", { python = process.execPath } = {}) {
  const folder = temporaryDirectory(t);
  const script = path.join(folder, "worker.mjs");
  fs.writeFileSync(script, WORKER);
  const clock = fakeClock();
  const events = [];
  const tts = createTts({
    python, script, voice: behaviour, threads: 2, modelsDir: folder, clock, log: (event, fields) => events.push({ event, ...fields }),
  });
  t.after(() => tts.stop());
  tts.start();
  if (behaviour === "ok") await until(() => tts.health().ready, "the voice to be ready");
  const read = (name) => (fs.existsSync(path.join(folder, name)) ? fs.readFileSync(path.join(folder, name), "utf8") : "");
  return { tts, clock, events, read };
}

async function all(heard) {
  const pieces = [];
  for await (const piece of heard.sound) pieces.push(piece.toString());
  return pieces;
}

test("a text is heard in the pieces it is made in, once", async (t) => {
  const { tts } = await startTts(t);
  const { voices, ...health } = tts.health();
  assert.deepEqual(health, { ready: true, voice: "ok", detail: "" });
  const id = tts.say("one two three");
  assert.match(id, /^[A-Za-z0-9-]{1,64}$/);
  assert.equal(tts.listen("another"), null);
  const heard = tts.listen(id);
  assert.equal(heard.rate, 24_000);
  assert.equal(tts.listen(id), null, "it is fetched once");
  assert.deepEqual(await all(heard), ["one", "two", "three"]);
  assert.equal(tts.listen(id), null);
});

test("a text is said in the voice that is asked for, or else in the companion's own", async (t) => {
  const { tts, read } = await startTts(t);
  const names = tts.health().voices.map(({ name }) => name);
  assert.equal(names[0], "ok", "the config's own comes first, though it is not one of ours");
  assert.ok(names.includes("Sir Bramwell"));
  assert.ok(!names.includes("Hugh"), "one that could not be loaded is not offered");
  for (const wanted of ["Sir Bramwell", "Hugh", "nobody", undefined]) await all(tts.listen(tts.say("one", wanted)));
  const asked = read("asked").trim().split("\n").map((line) => JSON.parse(line)).filter(({ text }) => text);
  assert.deepEqual(asked.map(({ voice }) => voice), ["Sir Bramwell", "ok", "ok", "ok"]);
});

test("the first piece is there before the last is made, and hanging up stops the rest", async (t) => {
  const { tts, read } = await startTts(t);
  const id = tts.say("one wait");
  const heard = tts.listen(id);
  const pieces = heard.sound[Symbol.asyncIterator]();
  assert.equal((await pieces.next()).value.toString(), "one");
  const next = pieces.next();
  heard.stop();
  assert.equal((await next).done, true);
  await until(() => read("asked").includes(`{"stop":"${id}"}`), "the worker to be told");
  assert.deepEqual(await all(tts.listen(tts.say("two"))), ["two"]);
});

test("a newer text takes the place of the one before it", async (t) => {
  const { tts, read } = await startTts(t);
  const first = tts.say("one wait");
  const heard = all(tts.listen(first));
  const second = tts.say("two");
  await heard;
  assert.equal(tts.listen(first), null);
  assert.deepEqual(await all(tts.listen(second)), ["two"]);
  assert.ok(read("asked").includes(`{"stop":"${first}"}`));
});

test("what nobody fetches is thrown away", async (t) => {
  const { tts, clock, events } = await startTts(t);
  const id = tts.say("one");
  await until(() => events.some((entry) => entry.event === "tts.said"));
  await clock.advance(15_000);
  assert.equal(tts.listen(id), null);
});

test("a text that cannot be said ends without sound, and the next one is said", async (t) => {
  const { tts, events } = await startTts(t);
  assert.deepEqual(await all(tts.listen(tts.say("broken"))), []);
  assert.equal(events.find((entry) => entry.event === "tts.failed").detail, "no such sound");
  assert.deepEqual(await all(tts.listen(tts.say("one"))), ["one"]);
});

test("a voice that stops ends what it was saying and comes back", async (t) => {
  const { tts, clock, events } = await startTts(t);
  assert.deepEqual(await all(tts.listen(tts.say("one die"))), ["one"]);
  await until(() => events.some((entry) => entry.event === "tts.stopped"));
  assert.equal(tts.say("two"), null, "while it is down nothing is said");
  assert.match(tts.health().detail, /stopped \(exit code 4\)\. It is started again in 1 s/);
  await clock.advance(1000);
  await until(() => tts.health().ready);
  assert.deepEqual(await all(tts.listen(tts.say("two"))), ["two"]);
});

test("a voice that hangs is replaced", async (t) => {
  const { tts, clock, events } = await startTts(t);
  const heard = all(tts.listen(tts.say("wait")));
  await clock.advance(10_000);
  assert.deepEqual(await heard, []);
  await until(() => events.some((entry) => entry.event === "tts.stopped"));
});

test("without its package there is no voice, and it is not tried again and again", async (t) => {
  for (const options of [undefined, { python: path.join(temporaryDirectory(t), "bin", "python") }]) {
    const { tts, clock, events, read } = await startTts(t, "missing", options);
    await until(() => events.some((entry) => entry.event === "tts.absent"));
    assert.equal(tts.health().ready, false);
    assert.match(tts.health().detail, /^No voice is installed/);
    assert.equal(tts.say("one"), null);
    await clock.advance(600_000);
    assert.ok(read("started-before").length <= 1);
  }
});

// ---- the routes

const fetchSpeech = (base, id, secret) => fetch(`${base}/v1/speech/${id}`, { headers: { Authorization: `Bearer ${secret}` } });
const WANTED = { "Content-Type": "application/json", "X-Mirror-Speech": "pcm" };

test("a mirror that wants to speak is told where the sound of an answer is", async (t) => {
  const { call, base, tts, config } = await startCompanion(t, [{ text: "It is 7:12." }]);
  const { body } = await call("POST", "/v1/ask", { body: JSON.stringify({ text: "what time is it?" }), headers: WANTED });
  assert.equal(body.reply, "It is 7:12.");
  assert.deepEqual(body.speech, { id: "speech-1" });
  assert.deepEqual(tts.said, ["It is seven twelve."]);
  const refused = await fetchSpeech(base, "speech-1", "wrong-secret");
  assert.equal(refused.status, 401);
  const sound = await fetchSpeech(base, "speech-1", config.secret);
  assert.equal(sound.status, 200);
  assert.equal(sound.headers.get("content-type"), "audio/pcm;rate=24000");
  assert.equal(await sound.text(), "It is seven twelve.");
  assert.equal((await fetchSpeech(base, "speech-9", config.secret)).status, 404);
});

test("greetings are said with their rows, and spoken requests are answered aloud", async (t) => {
  const { call, tts } = await startCompanion(t, [{ text: "Milk is on the list." }]);
  await call("POST", "/v1/ask", { body: JSON.stringify({ text: "good morning", source: "shortcut", shortcut: "good-morning" }), headers: WANTED });
  assert.match(tts.said[0], /^Good morning\. [A-Z]/);
  const { body } = await call("POST", "/v1/utterance", {
    body: speech("Mirror, add milk"), headers: { "Content-Type": "audio/wav", "X-Mirror-Addressed": "name", "X-Mirror-Speech": "pcm" },
  });
  assert.deepEqual(body.speech, { id: "speech-2" });
  assert.equal(tts.said[1], "Milk is on the list.");
});

test("nothing is said for a mirror that did not ask, for talk, or without a voice", async (t) => {
  const { call, ask, tts } = await startCompanion(t, [{ text: "Yes." }, { text: "Yes." }]);
  assert.equal((await ask("are you there?")).body.speech, undefined);
  const silence = await call("POST", "/v1/utterance", { body: speech("[BLANK_AUDIO]"), headers: { "Content-Type": "audio/wav", "X-Mirror-Speech": "pcm" } });
  assert.equal(silence.body.ignored, true);
  assert.equal(silence.body.speech, undefined);
  assert.deepEqual(tts.said, []);
  tts.ready = false;
  tts.detail = "No voice is installed.";
  const { status, body } = await call("POST", "/v1/ask", { body: JSON.stringify({ text: "and now?" }), headers: WANTED });
  assert.deepEqual([status, body.reply, body.speech], [200, "Yes.", undefined]);
  const health = (await call("GET", "/v1/health")).body;
  assert.equal(health.ok, true, "the voice is optional");
  assert.deepEqual(health.speech, { ready: false, voice: "Everly", voices: [], detail: "No voice is installed." });
});

test("an answer is said in the mirror's voice, and one that tells of another voice in that", async (t) => {
  const { call, tts, mirror } = await startCompanion(t, [
    { text: "Yes." },
    { calls: [{ tool: "set_sound", args: { voice: "bramwell" } }], text: "At your service." },
  ]);
  mirror.state.sound.speak = true;
  const headers = { ...WANTED, "X-Mirror-Voice": "Preston" };
  await call("POST", "/v1/ask", { body: JSON.stringify({ text: "are you there?" }), headers });
  const { body } = await call("POST", "/v1/ask", { body: JSON.stringify({ text: "sound like a knight" }), headers });
  assert.equal(mirror.state.sound.voice, "Sir Bramwell");
  assert.deepEqual(tts.voices, ["Preston", "Sir Bramwell"]);
  assert.equal(body.voice, undefined, "that is between the companion's own parts");
});

test("a voice can be heard before it is chosen", async (t) => {
  const { call, tts } = await startCompanion(t, []);
  const hear = (voice) => call("POST", "/v1/speech", { body: JSON.stringify({ voice }), headers: { "Content-Type": "application/json" } });
  assert.deepEqual((await hear("Preston")).body, { voice: "Preston", speech: { id: "speech-1" } });
  assert.match(tts.said[0], /I'm Preston/);
  assert.equal((await hear("")).body.voice, "Everly");
  tts.ready = false;
  assert.equal((await hear("Preston")).status, 503);
});

test("that words were taken for talk is shown and not said, and the log still has them as let pass", async (t) => {
  const { call, brain, tts, events } = await startCompanion(t, [{ text: "Never said." }]);
  brain.talk = ["I told him so"];
  const { body } = await call("POST", "/v1/utterance", {
    body: speech("I told him so"), headers: { "Content-Type": "audio/wav", "X-Mirror-Addressed": "name", "X-Mirror-Speech": "pcm" },
  });
  assert.match(body.reply, /^I thought that wasn't for me\. Say ".+" if it was\.$/);
  assert.deepEqual([body.ignored, body.listen, body.speech, body.quiet], [false, false, undefined, undefined]);
  assert.deepEqual(tts.said, []);
  const logged = events().find((entry) => entry.event === "exchange");
  assert.deepEqual([logged.ignored, logged.reply], [true, ""]);
});
