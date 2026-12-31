import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { parseConfig } from "../src/config.js";
import { createHabits } from "../src/habits.js";
import { createLog } from "../src/log.js";
import { createMemory } from "../src/memory.js";
import { createMirror } from "../src/mirror.js";
import { serve } from "../src/serve.js";
import { createTools, newTurn, runTool } from "../src/tools.js";
import { scriptedBrain } from "./fakes/brain.js";
import { fakeClock } from "./fakes/clock.js";
import { startFakeMirror } from "./fakes/mirror.js";
import { fakeStt } from "./fakes/stt.js";
import { fakeTts } from "./fakes/tts.js";

export const SECRET = "test-secret-0123456789";
export const MCP_KEY = "test-mcp-key-0123456789";

export function temporaryDirectory(t) {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "companion-test-"));
  t.after(() => fs.rmSync(folder, { recursive: true, force: true }));
  return folder;
}

/**
 * A whole companion on a free port, with a fake mirror, a scripted brain, a
 * fake speech-to-text, a fake voice and a clock that the test moves.
 *
 * @param {import("node:test").TestContext} t
 * @param {object[]} [script] The scripted brain's turns.
 * @param {object} [proactive] Proactive settings; everything is off unless given.
 * @param {{ mcp?: boolean, toolsOnly?: boolean }} [options] With `mcp`, programs on the network are served with
 *   {@link MCP_KEY}; with `toolsOnly`, they and nothing else.
 */
export async function startCompanion(t, script = [], proactive = {}, options = {}) {
  const clock = fakeClock();
  const mirror = await startFakeMirror({ now: clock.now });
  // Older recordings in these conversation fixtures address the device as "Mirror".
  mirror.state.customWakePhrase = "mirror";
  const lines = [];
  const log = createLog({ write: (line) => lines.push(line), clock, secrets: [SECRET, MCP_KEY, mirror.token] });
  const config = parseConfig({
    secret: SECRET,
    mirror: { host: mirror.host, port: mirror.port, token: mirror.token },
    provider: "a-provider",
    model: "a-model",
    proactive: { greet: false, morningBriefing: false, reminders: false, tend: false, ...proactive },
    mcp: { key: options.mcp || options.toolsOnly ? MCP_KEY : "" },
    stateDir: temporaryDirectory(t),
  });
  config.listen = { host: "127.0.0.1", port: 0 };
  const brain = scriptedBrain(clock, script);
  const stt = fakeStt(clock);
  const tts = fakeTts();
  const running = await serve(config, { clock, log, brain, stt, tts, toolsOnly: options.toolsOnly });
  t.after(async () => {
    await running.stop();
    await mirror.close();
  });
  const base = `http://127.0.0.1:${running.port}`;

  /** Sends a request to the companion and returns { status, body }. */
  async function call(method, route, { body, headers = {}, auth = `Bearer ${SECRET}` } = {}) {
    const response = await fetch(base + route, { method, body, headers: { ...(auth ? { Authorization: auth } : {}), ...headers } });
    const text = await response.text();
    return { status: response.status, body: text ? JSON.parse(text) : null };
  }

  return {
    clock,
    mirror,
    brain,
    stt,
    tts,
    lines,
    config,
    running,
    base,
    call,
    /** Says something to the mirror: posts a recording of the words. */
    say: (wav, { addressed = "name", id = "utt-1" } = {}) =>
      call("POST", "/v1/utterance", {
        body: wav,
        headers: { "Content-Type": "audio/wav", "X-Mirror-Addressed": addressed, "X-Mirror-Utterance": id },
      }),
    ask: (text, source = "controls") =>
      call("POST", "/v1/ask", { body: JSON.stringify({ text, source }), headers: { "Content-Type": "application/json" } }),
    /** The log lines so far, parsed. */
    events: () => lines.map((line) => JSON.parse(line)),
  };
}

/**
 * The tools against a fake mirror, without a server around them.
 *
 * @param {import("node:test").TestContext} t
 */
export async function startTools(t) {
  const clock = fakeClock();
  const fake = await startFakeMirror({ now: clock.now });
  const mirror = createMirror({ host: fake.host, port: fake.port, token: fake.token });
  const memory = createMemory(temporaryDirectory(t));
  t.after(async () => {
    mirror.close();
    await fake.close();
  });
  // The habits a fresh companion has, kept in memory only.
  const habits = createHabits({
    settings: { greet: true, morningBriefing: true, reminders: true, tend: true, tendMinutes: 60, quietHours: ["22:30", "06:30"] },
  });
  const tools = createTools({ mirror, memory, clock, log: () => {}, habits });
  /** Runs one tool as a model in a conversation would. */
  async function use(name, args = {}, turn = newTurn("conversation")) {
    const tool = tools.find((candidate) => candidate.name === name);
    return runTool(tool, args, turn);
  }
  return { clock, fake, mirror, memory, habits, tools, use };
}
