import { BrainError } from "./brain.js";
import { briefingHeadline, buildBriefing, createBriefingMemory } from "./briefing.js";
import { describeError } from "./log.js";
import { hearName } from "./name.js";
import { addresseeMessage, addresseeSystem, conversationMessage, conversationSystem } from "./prompt.js";
import { asksSomething, fitRows, headline, oneLine, withoutRepeat } from "./reply.js";
import { fetchState } from "./state.js";
import { newTurn, toolsFor } from "./tools.js";

// What speech recognition writes when it hears no words: [BLANK_AUDIO], (music).
const ANNOTATION = /[[(][^\])]*[\])]/g;
// What it writes for hum and hiss.
const HUM = /^you[\s.!?]*$/i;
// Words that join a second thing to the first: "brighter, and add milk".
const JOINS = /\b(?:and|then|also|plus)\b/i;
// What a request may be set off from by a comma without being two: "Brighter, please", "No, a bit more".
const ASIDE = /^(?:(?:please|thanks|thank you|hey|hi|hello|okay|ok|oh|so|well|yes|yeah|no|now|actually|sorry|mirror)\b\s*)*$/i;
// The decision whom words were said to is waited for no longer than this.
const JUDGED_WITHIN_MS = 6000;
// A caption that is late does not hold up the answer for longer than this.
const CAPTION_WITHIN_MS = 500;

const SECOND_LOOK =
  "Weigh those words once more before you let them pass. " +
  "They are for you if they ask for something you can do or tell (the time, the weather, the board, a list, a reminder, " +
  "the background, the brightness, the display), or greet you or thank you. Then answer them or act on them now. " +
  "They are not for you if someone is telling or asking another person something, or speaking about a mirror " +
  "and not to one. Then call ignore again.";

/**
 * Whether a request seems to ask for more than one thing: two are joined by
 * a word, or by a comma, a semicolon or a full stop with words on both sides
 * that are more than politeness. It is wrong now and then, and that costs
 * only the time of a confirmation written afterwards.
 */
export function asksSeveral(words) {
  const parts = words.replace(/\b([ap])\.\s?m\./gi, "$1m").split(/[,;.!?]+(?:\s+|$)/);
  return JOINS.test(words) || parts.filter((part) => !ASIDE.test(part.trim())).length > 1;
}

/**
 * Whom the words were said to, from what the model answered to that
 * question: the one of the two words it wrote, or "unknown" when it wrote
 * neither or both.
 *
 * @returns {"mirror"|"people"|"unknown"}
 */
export function whomOf(text) {
  const named = new Set((text.toLowerCase().match(/\b(?:mirror|people)\b/g) ?? []));
  return named.size === 1 ? [...named][0] : "unknown";
}

/** Whether a transcript holds no words that anyone could mean something by. */
function saysNothing(words) {
  return (words.match(/\p{L}/gu) ?? []).length < 2 || HUM.test(words);
}

/**
 * The answer to an utterance or a typed request, as section 3.1 of the
 * specification has it.
 *
 * @typedef {Object} Answer
 * @property {string} id
 * @property {string} heard
 * @property {string} reply The line to show, or the headline of a card.
 * @property {{ label: string, text: string }[]} details The rows of a card; empty when the answer is one line.
 * @property {number} [seconds] How long the glass should show it, when that is not left to the mirror.
 * @property {boolean} [quiet] True for a line that is only shown, also by a mirror that speaks.
 * @property {boolean} ignored
 * @property {string} reason
 * @property {boolean} listen Whether the mirror goes on listening, so that what is said next needs no name.
 * @property {string[]} acted
 * @property {{ stt: number, agent: number, total: number }} ms
 * @property {string} [error]
 */

/**
 * Handles what people say or type to the mirror: transcript, agent run, answer.
 *
 * @param {Object} parts
 * @param {import("./brain.js").Brain} parts.brain
 * @param {import("./stt.js").Stt} parts.stt
 * @param {import("./mirror.js").Mirror} parts.mirror
 * @param {import("./tools.js").Tool[]} parts.tools
 * @param {ReturnType<import("./memory.js").createMemory>} parts.memory
 * @param {ReturnType<import("./activity.js").createActivity>} parts.activity
 * @param {ReturnType<import("./recordings.js").createRecordings>} parts.recordings
 * @param {ReturnType<import("./queue.js").createQueue>} parts.queue
 * @param {ReturnType<import("./briefing.js").createBriefingMemory>} [parts.briefings] The last briefing shown, shared
 *   with the part that shows one by itself.
 * @param {(event: string, fields?: object) => void} parts.log
 * @param {import("./clock.js").Clock} parts.clock
 * @param {number} [parts.followUpMs] How long a conversation stays open after its last turn.
 * @param {number} [parts.agentTimeoutMs] The agent is cut off after this long.
 * @param {number} [parts.answerWithinMs] Whatever happens, an answer goes out by then.
 */
export function createAssistant({
  brain,
  stt,
  mirror,
  tools,
  memory,
  activity,
  recordings,
  queue,
  log,
  clock,
  briefings = createBriefingMemory(clock),
  followUpMs = 120_000,
  agentTimeoutMs = 30_000,
  answerWithinMs = 38_000,
}) {
  const conversationTools = toolsFor("conversation", tools);
  /** When the open conversation had its last turn; null when none is open. */
  let lastTurnAt = null;
  /** What the glass was last given to show as an answer. */
  let lastReply = "";
  /** Whether that answer asked for the request to be said again. */
  let askedAgain = false;
  let expiry = null;
  /** Counts agent runs for people, to tell when a state read on arrival has gone stale. */
  let turnsFinished = 0;

  const isFresh = () => lastTurnAt === null || clock.now() - lastTurnAt >= followUpMs;

  function readState() {
    // A state read while another run is under way, or before one finished,
    // may be out of date by the time it is used.
    const stale = queue.running;
    const epoch = turnsFinished;
    return fetchState(mirror, clock).then(
      (state) => ({ state, at: clock.now(), current: () => !stale && epoch === turnsFinished }),
      (error) => {
        log("state.unread", { detail: describeError(error) });
        return { state: null, at: clock.now(), current: () => !stale && epoch === turnsFinished };
      },
    );
  }

  /** Closes the conversation when its follow-up time is over. */
  function expire() {
    expiry = null;
    if (queue.running) {
      expiry = clock.setTimeout(expire, 5000);
      return;
    }
    if (lastTurnAt !== null && clock.now() - lastTurnAt < followUpMs) return;
    lastTurnAt = null;
    brain.endConversation().catch((error) => log("brain.session_not_closed", { detail: describeError(error) }));
  }

  function keepOpen() {
    lastTurnAt = clock.now();
    clock.clearTimeout(expiry);
    expiry = clock.setTimeout(expire, followUpMs);
  }

  /** Closes a session that was opened ahead for a request that then needed none. */
  function dropPrepared() {
    if (!queue.running && isFresh()) closeNow();
  }

  function closeNow() {
    lastTurnAt = null;
    clock.clearTimeout(expiry);
    expiry = null;
    brain.endConversation().catch((error) => log("brain.session_not_closed", { detail: describeError(error) }));
  }

  /**
   * Waits for the agent, but never longer than allowed: whatever the harness
   * does, the mirror gets its answer in time.
   */
  function within(run, ms) {
    return new Promise((resolve, reject) => {
      const timer = clock.setTimeout(() => reject(new BrainError("timeout", `No answer within ${ms} ms.`)), ms);
      run.then(resolve, reject).finally(() => clock.clearTimeout(timer));
    });
  }

  /**
   * Completes an answer, records it, and returns it. `addressed`, `named` and
   * `closing` are for the log alone: how the words came, whether the name was
   * found in them, and whether the answer came along with a tool call.
   */
  function finish({
    id, source, started, ms, heard = "", reply = "", details = [], seconds, ignored = false, reason = "", acted = [], error,
    addressed, named, closing, voice, passedOver = "", again = false, called = false, lastWord = false,
  }) {
    ms.total = clock.now() - started;
    // After an answer to something said aloud the mirror goes on listening.
    // Someone who types is not standing there, unless they were asked something.
    const spoken = source === "voice" || source === "shortcut";
    const listen = called || (!ignored && reply !== "" && !lastWord && (spoken || asksSomething(reply)));
    /** @type {Answer} */
    const answer = { id, heard, reply, details, ignored, reason, listen, acted, ms };
    if (!ignored) {
      lastReply = reply;
      askedAgain = again;
    }
    if (seconds !== undefined) answer.seconds = seconds;
    if (voice) answer.voice = voice;
    if (error) answer.error = error;
    activity.add({ at: started, source, heard, reply, details, acted, ignored, reason, ms: ms.total, error });
    log("exchange", { id, source, heard, reply, details: details.length > 0 ? details : undefined, ignored, reason, acted, ms, error, addressed, named, closing });
    // Whoever did speak to the mirror must not be left before a glass that goes dark without a word.
    return passedOver ? { ...answer, ignored: false, reply: passedOver, seconds: 4, quiet: true } : answer;
  }

  /** Whether the last answer asked for something, so that what is said next is most likely the reply to it. */
  const awaitsReply = () => lastReply === "" || asksSomething(lastReply) || askedAgain;

  /** Shows what was understood. A caption that fails is not worth more than a line in the log. */
  function showHeard(words) {
    return mirror
      .call("POST", "/api/v1/assistant/say", { body: { text: oneLine(words), kind: "heard" } })
      .catch((error) => log("heard.not_shown", { detail: describeError(error) }));
  }

  /**
   * Whether words that nobody can be sure of were said to the mirror. It is
   * asked beside the run that answers them, so a request waits no longer for
   * it, and it is over within its time whatever the harness does.
   *
   * @returns {Promise<"mirror"|"people"|"unknown">}
   */
  async function saidTo({ id, words, after }) {
    const asked = clock.now();
    const stop = new AbortController();
    try {
      const { text } = await within(
        brain.run({
          session: "proactive", aside: true, system: addresseeSystem(), prompt: addresseeMessage({ words, after }), tools: [],
          turn: newTurn("conversation"), timeoutMs: JUDGED_WITHIN_MS, signal: stop.signal,
        }),
        JUDGED_WITHIN_MS,
      );
      const whom = whomOf(text);
      log("request.judged", { id, whom, ms: clock.now() - asked });
      return whom;
    } catch (error) {
      stop.abort();
      log("request.not_judged", { id, detail: describeError(error) });
      return "unknown";
    }
  }

  /** The agent's part of an exchange, when its turn in the queue comes. */
  function converse({ id, source, addressed, named, words, started, ms, stateAhead, captioned = true }) {
    return queue.turn(async () => {
      const common = { id, source, started, ms, heard: words, addressed, named };
      // What the mirror shows may have been changed by the request served
      // before this one, so the state read on arrival is then read again.
      let seen = await stateAhead;
      if (!seen.current()) seen = await readState();
      const budget = Math.min(agentTimeoutMs, started + answerWithinMs - clock.now());
      if (budget < 2000) {
        return finish({ ...common, reply: "I was busy with something else. Please say it again.", again: true, error: "No time was left after waiting." });
      }
      const fresh = isFresh();
      // A briefing the glass showed a moment ago is told to the model, so
      // that "dismiss those" has something to refer to.
      const shown = briefings.recall();
      const turn = newTurn("conversation", seen.state, seen.at);
      turn.words = words;
      turn.severalAsked = asksSeveral(words);
      // The answer that a follow-up follows. One that asked for something expects these words.
      const after = addressed === "follow-up" ? lastReply : "";
      const expected = after !== "" && awaitsReply();
      // Whether the words are more likely talk than a request: its name was
      // taken for heard and is not in them, or the mirror only went on
      // listening after an answer.
      const doubtful = source === "voice" && (named === false || (addressed === "follow-up" && !awaitsReply()));
      // Then somebody else decides, and no tool acts before that is known.
      // Where there is no telling, the words are answered.
      const whom = doubtful ? saidTo({ id, words, after }) : null;
      const stop = new AbortController();
      let answered = false;
      let caption = null;
      /** Rejects as soon as the words are known to be talk: the run that answers them is over then. */
      let talk = null;
      if (whom) {
        turn.meant = whom.then((said) => said !== "people");
        talk = whom.then((said) => {
          // With the answer there already, the answer brings the words.
          if (said === "mirror" && !answered) caption = showHeard(words);
          if (said !== "people") return new Promise(() => {});
          stop.abort();
          throw new BrainError("aborted", "The words were not for the mirror.");
        });
        talk.catch(() => {});
      } else if (!captioned) showHeard(words);
      // Typed words cannot have been overheard, and a sentence that both the
      // mirror and the transcript have beginning with its name was said to it.
      turn.certain = source !== "voice" || named === true || doubtful;
      const agentStarted = clock.now();
      let text = "";
      let closing = false;
      let failure = null;
      const run = async (prompt, { fresh = false, aside = false, timeoutMs }) => {
        const running = brain.run({
          session: "conversation", aside, fresh, system: conversationSystem(memory.lines()), prompt, tools: conversationTools, turn, timeoutMs, signal: stop.signal,
        });
        const said = await within(talk ? Promise.race([running, talk]) : running, timeoutMs + 1500);
        text = said.text;
        closing = said.closing === true;
        return said;
      };
      try {
        // Doubtful words are answered in a copy of the conversation, which
        // is left as it is when they turn out to be talk or the run fails.
        const said = await run(
          conversationMessage({ words, source, addressed, named, after, expected, briefing: shown, snapshot: seen.state?.snapshot ?? null }),
          { fresh, aside: doubtful, timeoutMs: budget },
        );
        answered = true;
        if (doubtful) {
          if ((await whom) === "people") throw new BrainError("aborted", "The words were not for the mirror.");
          said.keep?.();
        }
        // A model that passed such words over all the same, and so said
        // nothing, is asked once more.
        const left = started + answerWithinMs - clock.now() - 1500;
        if (turn.certain && turn.ignored === null && !oneLine(text) && !turn.card && turn.changes === 0 && left >= 3000) {
          log("request.passed_over", { id });
          const again = await run(
            "Those words were addressed to you and are meant for you. Answer them now in one line, or act on them. Do not call ignore.",
            { aside: doubtful, timeoutMs: Math.min(agentTimeoutMs, left) },
          );
          again.keep?.();
        }
        // Words that may or may not have been for the mirror, and were
        // passed over, get a second look. Asked once, the model drops about
        // one request in four that was said to it, now this one and now
        // that; talk between people it drops both times.
        const leftToLook = started + answerWithinMs - clock.now() - 1500;
        if (!turn.certain && turn.ignored !== null && leftToLook >= 3000) {
          turn.ignored = null;
          log("request.second_look", { id });
          await run(SECOND_LOOK, { timeoutMs: Math.min(agentTimeoutMs, leftToLook) });
        }
      } catch (error) {
        failure = error;
        // Only someone who surely spoke to the mirror is told of trouble.
        if (doubtful && (await whom) !== "mirror") turn.ignored = "talk";
      }
      // A tool call that arrives after the answer has gone out must not act.
      turn.closed = true;
      turnsFinished += 1;
      ms.agent = clock.now() - agentStarted;
      const acted = turn.acted;

      // A caption on its way must not come after the answer and take its place.
      if (caption) await within(caption, CAPTION_WITHIN_MS).catch(() => {});
      // A session that failed was dropped with its conversation. One that was only a copy leaves the conversation open.
      if (failure && !(doubtful && !fresh)) closeNow();
      if (failure && turn.ignored === null) {
        const kind = failure instanceof BrainError ? failure.kind : "failed";
        let reply = "Something went wrong on my side.";
        const again = kind === "timeout" && turn.changes === 0;
        if (kind === "timeout") {
          reply = turn.changes > 0 ? "That took too long, but part of it is done." : "That took too long. Please try again.";
        } else if (kind === "not-ready") {
          reply = "I can't think right now. Please try again in a minute.";
        }
        return finish({ ...common, reply, again, acted, error: `${kind}: ${describeError(failure)}` });
      }
      if (turn.ignored !== null) {
        // Overheard talk does not open a conversation, and does not prolong one.
        if (fresh) closeNow();
        const wakePhrase = seen.state?.snapshot.wakePhrase;
        const trouble = failure && !(failure instanceof BrainError && failure.kind === "aborted");
        return finish({
          ...common, ignored: true, reason: "not-addressed", acted, error: trouble ? describeError(failure) : undefined,
          passedOver: trouble ? "" : `I thought that wasn't for me. Say ${wakePhrase ? `"${wakePhrase}"` : "my name"} if it was.`,
        });
      }
      if (turn.briefing) briefings.note(turn.briefing.briefing, turn.briefing.state);
      // Once the items of a briefing were dealt with, what it said of them is out of date.
      else if (shown && acted.some((name) => name === "board_update" || name === "board_remove")) briefings.forget();
      if (turn.card) {
        // The card a tool made is the answer; whatever the model wrote beside it is not shown.
        const details = fitRows(turn.card.details);
        keepOpen();
        return finish({ ...common, reply: headline(turn.card.reply, details), details, seconds: turn.card.seconds, acted, voice: turn.voice });
      }
      const reply = oneLine(withoutRepeat(text)) || (turn.changes > 0 ? "Done." : "I have no answer to that.");
      keepOpen();
      return finish({ ...common, reply, acted, closing, voice: turn.voice });
    });
  }

  return {
    /**
     * Something was said to the mirror.
     *
     * @param {Object} request
     * @param {string} request.id
     * @param {Buffer} request.wav The recording as it arrived, for the recordings folder.
     * @param {Buffer} request.pcm Its samples.
     * @param {number} request.seconds
     * @param {boolean} request.silent
     * @param {"name"|"window"|"follow-up"} request.addressed
     * @returns {Promise<Answer>}
     */
    async utterance({ id, wav, pcm, seconds, silent, addressed }) {
      const started = clock.now();
      const ms = { stt: 0, agent: 0, total: 0 };
      const common = { id, source: "voice", started, ms, addressed };
      if (silent || seconds < 0.3) {
        recordings.save(id, wav, started);
        return finish({ ...common, ignored: true, reason: "nothing-heard" });
      }
      // Everything that can start before the words are known starts now:
      // the transcription, the read of the mirror's state, and a session.
      const hearing = stt.transcribe(pcm);
      const stateAhead = readState();
      if (!queue.running) brain.prepare({ fresh: isFresh(), system: conversationSystem(memory.lines()), tools: conversationTools });
      recordings.save(id, wav, started);

      let transcript;
      try {
        transcript = (await hearing).text;
      } catch (error) {
        ms.stt = clock.now() - started;
        dropPrepared();
        return finish({ ...common, reply: "I could not hear that properly. Please say it again.", again: true, error: describeError(error) });
      }
      ms.stt = clock.now() - started;
      const plain = transcript.replace(ANNOTATION, " ").replace(/\s+/g, " ").trim();
      const seen = await stateAhead;
      let words = plain;
      /** Whether the name is in the words; undefined where nobody can tell. */
      let named;
      if (addressed === "name") {
        const heard = hearName(plain, seen.state?.snapshot.wakePhrase);
        words = heard.words;
        // Without the mirror's state its name is not known, and a name that was not found proves nothing.
        if (heard.found || seen.state) named = heard.found;
      }
      if (saysNothing(words)) {
        dropPrepared();
        // The name alone: the person waits for the mirror to listen, and speaks then.
        return finish({ ...common, named, called: named === true, heard: words, ignored: true, reason: "nothing-heard" });
      }
      // Shown at once, without waiting for it, so the person sees what was
      // understood. Words that may be talk are not put on the glass before
      // it is known that they were for the mirror.
      const captioned = named !== false && (addressed !== "follow-up" || awaitsReply());
      if (captioned) showHeard(words);
      return converse({ id, source: "voice", addressed, named, words, started, ms, stateAhead, captioned });
    },

    /**
     * Something was typed to the mirror.
     *
     * @param {{ id: string, text: string, source: "controls"|"test" }} request
     * @returns {Promise<Answer>}
     */
    ask({ id, text, source }) {
      const started = clock.now();
      const ms = { stt: 0, agent: 0, total: 0 };
      return converse({ id, source, words: text, started, ms, stateAhead: readState() });
    },

    /**
     * A greeting the mirror recognised by itself. It is answered with the
     * briefing, built from the mirror's state by code: no recording, no
     * model, and no place in the queue, since it only reads. An open
     * conversation is left as it is.
     *
     * @param {{ id: string, text: string, shortcut: "good-morning"|"good-afternoon"|"good-evening"|"good-night"|"home" }} request
     * @returns {Promise<Answer>}
     */
    async shortcut({ id, text, shortcut }) {
      const started = clock.now();
      const common = { id, source: "shortcut", started, ms: { stt: 0, agent: 0, total: 0 }, heard: text };
      let state;
      try {
        state = await fetchState(mirror, clock, { brief: true });
      } catch (error) {
        log("state.unread", { detail: describeError(error) });
        // The greeting alone is still an answer to a greeting.
        return finish({ ...common, lastWord: shortcut === "good-night", reply: briefingHeadline(shortcut), error: describeError(error) });
      }
      const briefing = buildBriefing(state, shortcut);
      briefings.note(briefing, state);
      // After "good night" the glass goes dark, and nothing more is waited for.
      return finish({ ...common, lastWord: shortcut === "good-night", reply: briefing.reply, details: briefing.details, seconds: briefing.seconds });
    },

    /** Ends an open conversation; used when the companion shuts down. */
    close() {
      clock.clearTimeout(expiry);
      expiry = null;
      lastTurnAt = null;
    },
  };
}
