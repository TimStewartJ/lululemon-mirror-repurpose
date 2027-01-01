import crypto from "node:crypto";
import http from "node:http";
import { SHORTCUTS } from "./briefing.js";
import { describeError } from "./log.js";
import { rpcFailure } from "./mcp.js";
import { spokenAnswer } from "./spoken.js";
import { readWav } from "./wav.js";

export const MAX_UTTERANCE_BYTES = 1_500_000;
export const MAX_MCP_BYTES = 256 * 1024;
const MAX_JSON_BYTES = 64 * 1024;
const FLOOD_BYTES = 8 * 1024 * 1024;
const ADDRESSED = ["name", "window", "follow-up"];

/** An answer that is not 200, with the sentence that explains it. */
class Refusal extends Error {
  constructor(status, message, headers = {}) {
    super(message);
    this.status = status;
    this.headers = headers;
  }
}

/** An answer that is sound, sent as it is made. */
class Sound {
  constructor(speech) {
    this.speech = speech;
  }
}

/**
 * The companion's HTTP side: what Mirror Home calls, and at /mcp what
 * programs on the home network call.
 *
 * @param {Object} parts
 * @param {string} parts.secret The bearer secret shared with the mirror.
 * @param {ReturnType<import("./assistant.js").createAssistant>} parts.assistant
 * @param {import("./tts.js").Tts} parts.tts
 * @param {{ event: (event: object) => void }} parts.proactive
 * @param {ReturnType<import("./activity.js").createActivity>} parts.activity
 * @param {ReturnType<import("./queue.js").createQueue>} parts.queue
 * @param {() => object} parts.health Builds the health report from what is already known.
 * @param {(event: string, fields?: object) => void} parts.log
 * @param {import("./clock.js").Clock} parts.clock
 * @param {import("./mcp.js").Mcp | null} [parts.mcp] The mirror's tools for programs on the network; null when they are not served.
 * @param {string} [parts.mcpKey] The bearer key those programs send, which is not the mirror's secret.
 * @returns {http.Server}
 */
export function createServer({ secret, assistant, tts, proactive, activity, queue, health, log, clock, mcp = null, mcpKey = "" }) {
  const digest = (given) => crypto.createHash("sha256").update(String(given ?? "")).digest();
  const expected = digest(`Bearer ${secret}`);
  const expectedOutside = mcp && mcpKey ? digest(`Bearer ${mcpKey}`) : null;
  let counter = 0;

  /** Compares in constant time; hashing first makes the lengths equal. */
  function authorized(request, wanted = expected) {
    return crypto.timingSafeEqual(digest(request.headers.authorization), wanted);
  }

  /**
   * What a program on the network sent to /mcp: JSON-RPC messages, each
   * answered by itself. No stream is kept open and no session is kept, so
   * only POST is taken.
   */
  async function outside(request) {
    if (!expectedOutside) {
      throw new Refusal(404, 'MCP is not switched on in this companion. On its machine, "node src/cli.js mcp-key" makes a key; then restart it.');
    }
    if (!authorized(request, expectedOutside)) {
      throw new Refusal(401, 'This needs the companion\'s MCP key as a bearer token: "Authorization: Bearer KEY". "node src/cli.js mcp-key" prints it.');
    }
    if (request.method !== "POST") throw new Refusal(405, "This route takes POST only: it keeps no stream open and no session.", { Allow: "POST" });
    const body = await readBody(request, MAX_MCP_BYTES, "The request body is larger than 256 KB.");
    let delivered;
    try {
      delivered = JSON.parse(body.toString("utf8"));
    } catch {
      return [400, rpcFailure(null, -32700, "The request body must be JSON.")];
    }
    const answer = await mcp.receive(delivered);
    return answer ? [200, answer] : [202, null];
  }

  /**
   * Has an answer spoken for a mirror that said it wants to say it aloud, and
   * names the sound in the answer. The answer does not wait for it.
   */
  function voiced(request, { voice, quiet, ...answer }) {
    if (request.headers["x-mirror-speech"] !== "pcm" || quiet || answer.ignored || !answer.reply) return answer;
    try {
      // Whoever has just chosen another voice is told so in that one.
      const id = tts.say(spokenAnswer(answer), voice ?? request.headers["x-mirror-voice"]);
      return id ? { ...answer, speech: { id } } : answer;
    } catch (error) {
      log("speech.failed", { detail: describeError(error) });
      return answer;
    }
  }

  async function route(request, url) {
    const path = url.pathname;
    if (path === "/v1/health") {
      requireMethod(request, "GET");
      return [200, health()];
    }
    if (path === "/v1/activity") {
      requireMethod(request, "GET");
      const limit = url.searchParams.get("limit") ?? "20";
      if (!/^\d{1,3}$/.test(limit) || Number(limit) < 1 || Number(limit) > 200) {
        throw new Refusal(400, "limit must be a whole number from 1 to 200.");
      }
      return [200, { entries: activity.recent(Number(limit)) }];
    }
    if (path === "/v1/event") {
      requireMethod(request, "POST");
      const event = await readJson(request);
      if (typeof event.type !== "string" || event.type.length === 0 || event.type.length > 40) {
        throw new Refusal(400, "An event needs a type, such as \"presence\".");
      }
      proactive.event(event);
      return [202, { accepted: true }];
    }
    if (path === "/v1/ask") {
      requireMethod(request, "POST");
      const body = await readJson(request);
      const text = typeof body.text === "string" ? body.text.trim() : "";
      if (text.length < 1 || text.length > 500) {
        throw new Refusal(400, "text must be 1 to 500 characters.");
      }
      if (body.source !== undefined && typeof body.source !== "string") {
        throw new Refusal(400, "source must be text, such as \"controls\".");
      }
      counter += 1;
      const id = `ask-${clock.now().toString(36)}-${counter}`;
      // A greeting the mirror recognised itself only reads the mirror, so it
      // does not wait behind a request that is being served and is never
      // turned away as one too many. A shortcut this companion does not
      // know is taken as the words it came with.
      if (body.source === "shortcut" && SHORTCUTS.includes(body.shortcut)) {
        return [200, voiced(request, await assistant.shortcut({ id, text, shortcut: body.shortcut }))];
      }
      const leave = enter();
      try {
        return [200, voiced(request, await assistant.ask({ id, text, source: body.source === "test" ? "test" : "controls" }))];
      } finally {
        leave();
      }
    }
    if (path === "/v1/utterance") {
      requireMethod(request, "POST");
      const addressed = String(request.headers["x-mirror-addressed"] ?? "name").toLowerCase();
      if (!ADDRESSED.includes(addressed)) {
        throw new Refusal(400, "X-Mirror-Addressed must be name, window or follow-up.");
      }
      counter += 1;
      const id = String(request.headers["x-mirror-utterance"] ?? `u-${clock.now().toString(36)}-${counter}`);
      if (!/^[A-Za-z0-9-]{1,64}$/.test(id)) {
        throw new Refusal(400, "X-Mirror-Utterance must be 1 to 64 letters, digits or dashes.");
      }
      const wav = await readBody(request, MAX_UTTERANCE_BYTES, "The recording is larger than 1,500,000 bytes.");
      const sound = readWav(wav);
      if (sound.problem) throw new Refusal(400, sound.problem);
      const leave = enter();
      try {
        return [200, voiced(request, await assistant.utterance({ id, wav, addressed, ...sound }))];
      } finally {
        leave();
      }
    }
    if (path === "/v1/speech") {
      requireMethod(request, "POST");
      const body = await readJson(request);
      const { voice, voices } = tts.health();
      const name = voices.some((each) => each.name === body.voice) ? body.voice : voice;
      const id = tts.say(`Hello, I'm ${name}. This is how I sound when I answer you.`, name);
      if (!id) throw new Refusal(503, tts.health().detail || "There is no voice.");
      return [200, { voice: name, speech: { id } }];
    }
    if (path.startsWith("/v1/speech/")) {
      requireMethod(request, "GET");
      const speech = tts.listen(path.slice("/v1/speech/".length));
      if (!speech) throw new Refusal(404, "That is not being said, or has been fetched already.");
      return [200, new Sound(speech)];
    }
    throw new Refusal(404, "There is no such route.");
  }

  function enter() {
    const leave = queue.enter();
    if (!leave) throw new Refusal(429, "Busy");
    return leave;
  }

  return http.createServer((request, response) => {
    const started = clock.now();
    // A request line such as "GET //" names no address at all. Anyone on the network can send one, so it is
    // answered here: thrown, it would end the companion before the secret was asked for.
    const url = URL.parse(request.url ?? "/", "http://companion");
    if (!url) {
      response.setHeader("Connection", "close");
      send(response, 400, { error: "The request names no address that can be read." });
      log("request.refused", { status: 400, detail: "unreadable address" });
      return;
    }
    const program = url.pathname === "/mcp";
    // At /mcp a refusal is written as a JSON-RPC error, which is where a client of that protocol looks.
    const refusal = (message) => (program ? rpcFailure(null, -32000, message) : { error: message });
    Promise.resolve()
      .then(() => {
        if (program) return outside(request);
        if (!authorized(request)) throw new Refusal(401, "Unauthorized");
        return route(request, url);
      })
      .then(
        ([status, body]) => send(response, status, body),
        (error) => {
          if (error instanceof Refusal) {
            // A body that was not read to its end would be taken for the next
            // request, so that connection is closed after the answer.
            if (!request.complete) response.setHeader("Connection", "close");
            for (const [name, value] of Object.entries(error.headers)) response.setHeader(name, value);
            send(response, error.status, refusal(error.message));
            if (error.status !== 401) log("request.refused", { path: url.pathname, status: error.status, detail: error.message });
            return;
          }
          log("request.failed", { path: url.pathname, detail: describeError(error) });
          send(response, 500, refusal("The companion could not handle the request."));
        },
      )
      .finally(() => {
        const ms = clock.now() - started;
        if (url.pathname !== "/v1/health") log("request", { method: request.method, path: url.pathname, status: response.statusCode, ms });
      });
  });
}

function requireMethod(request, method) {
  if (request.method !== method) throw new Refusal(405, `This route takes ${method} only.`);
}

function send(response, status, body) {
  if (body instanceof Sound) {
    stream(response, body.speech);
    return;
  }
  if (response.headersSent || response.destroyed) return;
  // A message that gets no answer is accepted with nothing after it.
  if (body === null) {
    response.writeHead(status, { "Content-Length": 0, "Cache-Control": "no-store" });
    response.end();
    return;
  }
  const payload = Buffer.from(JSON.stringify(body), "utf8");
  response.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Content-Length": payload.length,
    "Cache-Control": "no-store",
  });
  response.end(payload);
}

/** Sends sound while it is being made. A mirror that hangs up has heard enough, and the rest is not made. */
async function stream(response, { rate, sound, stop }) {
  response.on("close", stop);
  if (response.destroyed) {
    stop();
    return;
  }
  response.writeHead(200, { "Content-Type": `audio/pcm;rate=${rate}`, "Cache-Control": "no-store" });
  for await (const piece of sound) response.write(piece);
  response.end();
}

/**
 * Reads a request body up to a limit; more than that is a 413. A body that is
 * somewhat too large is still read to its end and thrown away, so that the
 * sender gets the answer and not a broken connection. A flood is cut off.
 */
function readBody(request, limit, tooLarge) {
  return new Promise((resolve, reject) => {
    const flood = limit + FLOOD_BYTES;
    if (Number(request.headers["content-length"]) > flood) {
      reject(new Refusal(413, tooLarge));
      return;
    }
    let chunks = [];
    let size = 0;
    request.on("data", (chunk) => {
      size += chunk.length;
      if (size <= limit) {
        chunks.push(chunk);
        return;
      }
      chunks = [];
      if (size > flood) {
        request.pause();
        reject(new Refusal(413, tooLarge));
      }
    });
    request.on("end", () => {
      if (size > limit) reject(new Refusal(413, tooLarge));
      else resolve(Buffer.concat(chunks));
    });
    request.on("error", () => reject(new Refusal(400, "The request body could not be read.")));
    request.on("aborted", () => reject(new Refusal(400, "The request was cut off.")));
  });
}

async function readJson(request) {
  const body = await readBody(request, MAX_JSON_BYTES, "The request body is larger than 64 KB.");
  let value;
  try {
    value = JSON.parse(body.toString("utf8"));
  } catch {
    throw new Refusal(400, "The request body must be JSON.");
  }
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw new Refusal(400, "The request body must be a JSON object.");
  }
  return value;
}
