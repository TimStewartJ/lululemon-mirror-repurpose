import { BrainError } from "../../src/brain.js";
import { addresseeSystem } from "../../src/prompt.js";
import { closingOf, runTool } from "../../src/tools.js";

/**
 * A brain that follows a script: for each turn a list of tool calls and a
 * final text. It runs the real tools, so a test sees what a model making
 * those calls would cause.
 *
 * A turn in the script may have:
 *   calls   [{ tool, args }], where args may be a function of the results so far
 *   text    the final message, or a function of the tool results; not asked for when the call brought a
 *           closing line that ends the turn, as with the real one
 *   fail    an error to throw in place of an answer
 *   hangs   true to never answer, until the timeout or the signal
 *   before  a function to await before anything else
 *
 * @param {import("../../src/clock.js").Clock} clock
 * @param {object[]} [script]
 */
export function scriptedBrain(clock, script = []) {
  const brain = {
    /** What each run was given and what its tools answered. */
    runs: [],
    prepared: [],
    /** What it was asked about whom words were said to; those in `talk` it takes for said to people. */
    judged: [],
    talk: [],
    /** Awaited before it says so, when set. */
    judging: null,
    ended: 0,
    /** How many turns had aside were made part of the open conversation. */
    kept: 0,
    ready: true,
    detail: "",
    script,
    /** How often it was started. */
    started: 0,

    async start() {
      brain.started += 1;
    },
    async stop() {},
    health: () => ({ ready: brain.ready, detail: brain.detail }),
    prepare: (run) => brain.prepared.push(run.fresh),
    async endConversation() {
      brain.ended += 1;
    },

    async run(run) {
      if (!brain.ready) throw new BrainError("not-ready", brain.detail);
      // The question of whom words were said to takes no turn of the script.
      if (run.system === addresseeSystem()) {
        brain.judged.push(run.prompt);
        await brain.judging?.();
        return { text: brain.talk.some((words) => run.prompt.includes(`: "${words}"`)) ? "people" : "mirror" };
      }
      const turn = brain.script.shift() ?? { text: "Done." };
      const results = [];
      const answer = (said) => (run.aside ? { ...said, keep: () => (brain.kept += 1) } : said);
      brain.runs.push({
        session: run.session,
        fresh: run.fresh ?? false,
        aside: run.aside ?? false,
        signal: run.signal,
        system: run.system,
        prompt: run.prompt,
        tools: run.tools.map((tool) => tool.name),
        timeoutMs: run.timeoutMs,
        results,
      });
      if (turn.before) await turn.before();
      if (turn.hangs) {
        return new Promise((resolve, reject) => {
          clock.setTimeout(() => reject(new BrainError("timeout", "The scripted model never answered.")), run.timeoutMs);
          run.signal?.addEventListener("abort", () => reject(new BrainError("aborted", "Stopped for a person.")));
        });
      }
      if (turn.fail) throw turn.fail;
      for (const call of turn.calls ?? []) {
        const tool = run.tools.find((candidate) => candidate.name === call.tool);
        if (!tool) throw new Error(`The script calls ${call.tool}, which this run was not given.`);
        const args = typeof call.args === "function" ? call.args(results) : call.args;
        const result = await runTool(tool, args, run.turn);
        results.push(result);
        const line = closingOf(tool, args, result, run.turn, turn.calls.length);
        if (line) return answer({ text: line, closing: true });
        if (tool.endsTurn && !result.error) return answer({ text: "" });
      }
      return answer({ text: typeof turn.text === "function" ? turn.text(results) : turn.text ?? "" });
    },
  };
  return brain;
}
