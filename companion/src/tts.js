import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { systemClock } from "./clock.js";
import { lines } from "./stt.js";
import { voicesWith } from "./voices.js";

const WORKER = fileURLToPath(new URL("./tts_worker.py", import.meta.url));
const FIRST_RETRY_MS = 1000;
const LONGEST_RETRY_MS = 60_000;
// The mirror asks for the sound at once, or not at all.
const KEPT_MS = 15_000;
// The first words take a fraction of a second. A worker that takes this long to go on is stuck.
const STUCK_MS = 10_000;

/**
 * The companion's voice as the rest of it sees it.
 *
 * @typedef {Object} Tts
 * @property {() => void} start
 * @property {() => Promise<void>} stop
 * @property {() => { ready: boolean, voice: string, voices: { name: string, description: string }[], detail: string }} health
 *   Its own voice, and those that can be asked for by name.
 * @property {(text: string, voice?: string) => string | null} say Begins to speak a text and returns the id its sound is
 *   fetched by; null when there is no voice. A name that is not among its voices gets its own. It speaks for one mirror,
 *   so what it was saying before is given up.
 * @property {(id: string) => { rate: number, sound: AsyncGenerator<Buffer>, stop: () => void } | null} listen The sound
 *   of a text, mono 16-bit samples as they are made, and how to give up the rest. Once only; null for an id that is not known.
 */

/**
 * Runs the Python worker that speaks and keeps it running. The voice is
 * optional: without its package this says so in its health and nothing else
 * changes.
 *
 * @param {Object} options
 * @param {string} options.python The Python that has ptts installed.
 * @param {string} options.voice The one for a mirror that names no other.
 * @param {number} options.threads
 * @param {string} options.modelsDir Where the voice is kept.
 * @param {string} [options.script] The worker to run; tests supply their own.
 * @param {(event: string, fields?: object) => void} [options.log]
 * @param {import("./clock.js").Clock} [options.clock]
 * @returns {Tts}
 */
export function createTts({ python, voice, threads, modelsDir, script = WORKER, log = () => {}, clock = systemClock }) {
  let child = null;
  let ready = false;
  let stopped = true;
  let rate = 0;
  const offered = voicesWith(voice);
  /** What the worker could load of them. */
  let voices = [];
  let detail = "Not started.";
  let retryMs = FIRST_RETRY_MS;
  let retryTimer = null;
  let nextId = 1;
  /** @type {{ id: string, chunks: Buffer[], over: boolean, taken: boolean, timer: unknown, wake: () => void } | null} */
  let current = null;

  function launch() {
    retryTimer = null;
    if (stopped) return;
    ready = false;
    detail = "The voice is loading.";
    const env = { ...process.env, PYTHONUNBUFFERED: "1", PYTHONIOENCODING: "utf-8", HF_HOME: modelsDir };
    const started = spawn(python, [script, voice, String(threads), offered.map(({ name }) => name).join(",")], { env, stdio: ["pipe", "pipe", "pipe"] });
    child = started;
    let fatal = "";
    let missing = false;
    lines(started.stdout, (line) => {
      let message;
      try {
        message = JSON.parse(line);
      } catch {
        log("tts.output", { line: line.slice(0, 300) });
        return;
      }
      if (message.event === "ready") {
        ready = true;
        rate = message.rate;
        voices = offered.filter(({ name }) => message.voices.includes(name));
        detail = "";
        retryMs = FIRST_RETRY_MS;
        log("tts.ready", { voice, voices: voices.length, rate, loadMs: message.loadMs });
      } else if (message.event === "fatal") {
        fatal = message.detail;
        missing = message.missing === true;
      } else if (message.id !== undefined) {
        heard(message);
      }
    });
    lines(started.stderr, (line) => log("tts.stderr", { line: line.slice(0, 300) }));
    started.stdin.on("error", () => {});
    started.on("error", (error) => {
      missing = error.code === "ENOENT";
      ended(started, missing ? `No voice is installed: there is no Python at ${python}.` : `The voice could not be started: ${error.message}`, missing);
    });
    started.on("exit", (code) => ended(started, fatal || `The voice stopped (exit code ${code}).`, missing));
  }

  function ended(which, why, missing) {
    if (child !== which) return;
    child = null;
    ready = false;
    finish(current);
    if (stopped) return;
    if (missing) {
      detail = why;
      log("tts.absent", { detail: why });
      return;
    }
    detail = `${/[.!?]$/.test(why) ? why : `${why}.`} It is started again in ${Math.round(retryMs / 1000)} s.`;
    log("tts.stopped", { detail: why, retryMs });
    retryTimer = clock.setTimeout(launch, retryMs);
    retryMs = Math.min(retryMs * 2, LONGEST_RETRY_MS);
  }

  /** What the worker made of the text that is being spoken now; of one before it nothing is wanted. */
  function heard(message) {
    if (current?.id !== message.id || current.over) return;
    if (message.pcm) {
      current.chunks.push(Buffer.from(message.pcm, "base64"));
      watch(current);
      current.wake();
      return;
    }
    if (message.error) log("tts.failed", { detail: message.error });
    else log("tts.said", { firstMs: message.firstMs, ms: message.ms });
    finish(current);
  }

  /** Starts the wait for the next piece anew. */
  function watch(speech) {
    clock.clearTimeout(speech.timer);
    speech.timer = clock.setTimeout(() => {
      log("tts.stuck", {});
      finish(speech);
      child?.kill();
    }, STUCK_MS);
  }

  /** All of it is there; it is kept for a moment, for a mirror that has not asked for it yet. */
  function finish(speech) {
    if (!speech || speech.over) return;
    speech.over = true;
    clock.clearTimeout(speech.timer);
    if (!speech.taken) speech.timer = clock.setTimeout(() => drop(speech), KEPT_MS);
    speech.wake();
  }

  /** Nobody wants the rest. */
  function drop(speech) {
    if (!speech) return;
    if (!speech.over) child?.stdin.write(JSON.stringify({ stop: speech.id }) + "\n");
    speech.over = true;
    clock.clearTimeout(speech.timer);
    speech.chunks.length = 0;
    speech.wake();
    if (current === speech) current = null;
  }

  async function* sound(speech) {
    try {
      for (;;) {
        while (speech.chunks.length > 0) yield speech.chunks.shift();
        if (speech.over) return;
        await new Promise((resolve) => (speech.wake = resolve));
      }
    } finally {
      drop(speech);
    }
  }

  return {
    start() {
      if (!stopped) return;
      stopped = false;
      launch();
    },

    async stop() {
      stopped = true;
      clock.clearTimeout(retryTimer);
      drop(current);
      const running = child;
      child = null;
      ready = false;
      detail = "Stopped.";
      if (!running) return;
      await new Promise((resolve) => {
        running.once("exit", resolve);
        running.once("error", resolve);
        // The worker ends by itself when its input closes.
        running.stdin.end();
        setTimeout(() => running.kill(), 2000).unref();
      });
    },

    health: () => ({ ready, voice, voices, detail }),

    say(text, wanted) {
      if (!ready || !child || !text) return null;
      drop(current);
      // Not to be guessed from the one before: the count begins anew with the companion.
      const id = `${clock.now().toString(36)}-${nextId++}`;
      current = { id, chunks: [], over: false, taken: false, timer: null, wake: () => {} };
      child.stdin.write(JSON.stringify({ id, text, voice: voices.some(({ name }) => name === wanted) ? wanted : voice }) + "\n");
      watch(current);
      return id;
    },

    listen(id) {
      const speech = current;
      if (!speech || speech.id !== id || speech.taken) return null;
      speech.taken = true;
      if (speech.over) clock.clearTimeout(speech.timer);
      return { rate, sound: sound(speech), stop: () => drop(speech) };
    },
  };
}
