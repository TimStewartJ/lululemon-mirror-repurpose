import { VOICES } from "../../src/voices.js";

/**
 * The companion's voice for the tests: it "says" a text as the text's own
 * bytes, in pieces that a test lets go one by one or all at once.
 */
export function fakeTts() {
  const tts = {
    ready: true,
    detail: "",
    /** Every text it was asked to say. */
    said: [],
    /** The voice each was wanted in. */
    voices: [],
    /** How often a mirror hung up before the end, or a newer text took the place. */
    stopped: 0,
    started: 0,

    start() {
      tts.started += 1;
    },
    async stop() {},
    health: () => ({ ready: tts.ready, voice: "Everly", voices: tts.ready ? VOICES : [], detail: tts.detail }),
    say(text, voice) {
      if (!tts.ready) return null;
      tts.said.push(text);
      tts.voices.push(voice);
      return `speech-${tts.said.length}`;
    },
    listen(id) {
      if (id !== `speech-${tts.said.length}`) return null;
      const text = tts.said.at(-1);
      async function* sound() {
        yield Buffer.from(text.slice(0, 4));
        yield Buffer.from(text.slice(4));
      }
      return { rate: 24_000, sound: sound(), stop: () => (tts.stopped += 1) };
    },
  };
  return tts;
}
