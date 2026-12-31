/**
 * The voices the mirror offers, of the 50 or so English ones that Phonon has:
 * few enough to choose from by listening, and unlike each other. All of them
 * read our answers without a mistake and are about equally loud.
 *
 * @type {{ name: string, description: string }[]}
 */
export const VOICES = [
  { name: "Everly", description: "Woman, American, relaxed" },
  { name: "Hadley", description: "Woman, American, calm and even" },
  { name: "Preston", description: "Man, American, low and steady" },
  { name: "Miles", description: "Man, American, lively" },
  { name: "Bryony", description: "Woman, British, soft and warm" },
  { name: "Imogen", description: "Woman, British, bright and friendly" },
  { name: "Hugh", description: "Man, British, gentle" },
  { name: "Sir Bramwell", description: "A pompous English knight" },
];

/** Those voices, with the one of the config before them if it is another. */
export function voicesWith(own) {
  return VOICES.some(({ name }) => name === own) ? VOICES : [{ name: own, description: "" }, ...VOICES];
}
