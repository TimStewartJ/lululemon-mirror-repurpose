/**
 * The mirror's name at the start of what was said: finding it, also where
 * speech recognition misspelled it, and taking it off.
 */

const NAME = /^\s*(?:(?:hey|hi|ok|okay)[\s,]+)?(?:mirror|mira|mirra)\b[\s,.!?;:-]*/i;

/** Takes one leading "mirror", "hey mirror" and the like off a transcript. */
export function withoutName(transcript, wakePhrase) {
  if (typeof wakePhrase !== "string" || !wakePhrase.trim() || wakePhrase === "mirror") {
    return transcript.replace(NAME, "").trim();
  }
  const escaped = wakePhrase.trim().split(/\s+/).map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const leading = new RegExp("^\\s*" + escaped.join("[\\s,.!?;:-]+") + "\\b[\\s,.!?;:-]*", "i");
  return transcript.replace(leading, "").trim();
}

// The greeting of a wake phrase says little, since people greet one another
// all day: the words after it must be alike by themselves as well.
const GREETING = /^(?:hey|hi|hello|ok|okay)$/;
// Someone who begins so speaks of a mirror, or of a friend, and not to one.
const SPEAKS_OF = /^\s*(a|an|the|my|your|his|her|our|their|this|that)\b/i;

/** Sounds that a recogniser takes for one another across a room, one group to a line. */
const ALIKE = ["aeiouy", "bpfvw", "dtkgcq", "szxjc", "mn", "rlw"];

/** What it costs to take one letter for another: less within a group. */
function swap(a, b) {
  if (a === b) return 0;
  return ALIKE.some((group) => group.includes(a) && group.includes(b)) ? 0.5 : 1;
}

/** What it costs to leave a letter out or put one in: vowels and h are heard, and missed, most easily. */
const slip = (letter) => ("aeiouyhw".includes(letter) ? 0.5 : 1);

/** How alike two runs of letters are, from 0 to 1: one less the cost of making the one into the other. */
function likeness(one, other) {
  let row = [0];
  for (const letter of other) row.push(row.at(-1) + slip(letter));
  for (const a of one) {
    const next = [row[0] + slip(a)];
    for (let index = 0; index < other.length; index++) {
      next.push(Math.min(row[index] + swap(a, other[index]), row[index + 1] + slip(a), next[index] + slip(other[index])));
    }
    row = next;
  }
  return Math.max(0, 1 - row.at(-1) / Math.max(one.length, other.length, 1));
}

/** The letters of a text, plain and in lower case, a doubled one once. */
const spelled = (text) => text.toLowerCase().normalize("NFD").replace(/[^a-z]/g, "").replace(/(.)\1+/g, "$1");

// How alike the first words must be to the wake phrase, and to its name
// without the greeting; or somewhat less in all where the name itself is
// plain. Set by trying what Whisper made of 960 phrases spoken by synthetic
// voices, near and as from across a room, and of 432 stretches of reading and talk.
const ALIKE_ENOUGH = [
  { phrase: 0.7, name: 0.65 },
  { phrase: 0.6, name: 0.8 },
];

/**
 * Looks for the wake phrase at the start of a transcript whose sound the
 * mirror took for it, and takes it off. Speech recognition does not know the
 * name and writes what it makes of it: "Hey Mira", "Pay mirror", "Hey
 * Machai". So the first words are compared by their sounds with the phrase,
 * one word more or fewer than it has allowed for.
 *
 * @param {string} transcript
 * @param {string} [wakePhrase] One to four words; "mirror" when a mirror does not say.
 * @returns {{ found: boolean, words: string }} `words` is the transcript without the name, or as it was.
 */
export function hearName(transcript, wakePhrase) {
  const exact = withoutName(transcript, wakePhrase);
  if (exact !== transcript.trim()) return { found: true, words: exact };
  const missing = { found: false, words: transcript };
  const phrase = (wakePhrase?.trim() || "mirror").split(/\s+/).map(spelled);
  const speaksOf = SPEAKS_OF.exec(transcript);
  if (speaksOf && spelled(speaksOf[1]) !== phrase[0]) return missing;
  const greets = phrase.length > 1 && GREETING.test(phrase[0]);
  const whole = phrase.join("");
  const name = phrase.slice(greets ? 1 : 0).join("");
  const heard = [...transcript.matchAll(/[\p{L}\p{N}']+/gu)]
    .slice(0, phrase.length + 1)
    .map((word) => ({ letters: spelled(word[0]), end: word.index + word[0].length }));
  // "Mirrors are expensive", "Hello friends": about several, or to them.
  if (heard.some(({ letters }) => phrase.some((word) => !GREETING.test(word) && letters === `${word}s`))) return missing;

  let best = { phrase: 0, name: 0, end: 0 };
  heard.forEach(({ end }, last) => {
    const from = (first) => heard.slice(first, last + 1).map((word) => word.letters).join("");
    const alike = likeness(from(0), whole);
    if (alike <= best.phrase) return;
    // The greeting may be a word of its own, or have run into the name.
    best = { phrase: alike, name: greets ? Math.max(likeness(from(0), name), likeness(from(1), name)) : alike, end };
  });
  if (!ALIKE_ENOUGH.some((least) => best.phrase >= least.phrase && best.name >= least.name)) return missing;
  return { found: true, words: transcript.slice(best.end).replace(/^[\s,.!?;:-]+/, "").trim() };
}
