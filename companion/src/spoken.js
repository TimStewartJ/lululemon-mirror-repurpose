/**
 * Turns an answer as it is written on the glass into the words a voice is to
 * say. The voice reads plain words well and guesses at everything else: it
 * misreads "Dec 31", "Thu" and "1 1/2". So nothing but words leaves here, for
 * what the mirror's answers hold.
 */

const ONES = [
  "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen",
  "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
];
const TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"];
const SCALES = [[1_000_000_000, "billion"], [1_000_000, "million"], [1000, "thousand"], [100, "hundred"]];
const IRREGULAR = { one: "first", two: "second", three: "third", five: "fifth", eight: "eighth", nine: "ninth", twelve: "twelfth" };
const PARTS = {
  2: ["half", "halves"], 3: ["third", "thirds"], 4: ["quarter", "quarters"], 5: ["fifth", "fifths"], 6: ["sixth", "sixths"], 8: ["eighth", "eighths"],
};
const WRITTEN_FRACTIONS = {
  "½": "1/2", "⅓": "1/3", "⅔": "2/3", "¼": "1/4", "¾": "3/4", "⅕": "1/5", "⅖": "2/5", "⅗": "3/5", "⅘": "4/5", "⅙": "1/6", "⅚": "5/6",
  "⅛": "1/8", "⅜": "3/8", "⅝": "5/8", "⅞": "7/8",
};
const MONTHS = [
  "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December",
];
const DAYS = { mon: "Monday", tue: "Tuesday", tues: "Tuesday", wed: "Wednesday", thu: "Thursday", thur: "Thursday", thurs: "Thursday", fri: "Friday", sat: "Saturday", sun: "Sunday" };
/** What a unit after a number is called: for one of them, and for more. */
const UNITS = {
  mph: ["mile per hour", "miles per hour"], "km/h": ["kilometer per hour", "kilometers per hour"], kmh: ["kilometer per hour", "kilometers per hour"],
  kph: ["kilometer per hour", "kilometers per hour"], "m/s": ["meter per second", "meters per second"],
  hours: ["hour", "hours"], hour: ["hour", "hours"], hrs: ["hour", "hours"], hr: ["hour", "hours"], h: ["hour", "hours"],
  minutes: ["minute", "minutes"], minute: ["minute", "minutes"], mins: ["minute", "minutes"], min: ["minute", "minutes"],
  seconds: ["second", "seconds"], second: ["second", "seconds"], secs: ["second", "seconds"], sec: ["second", "seconds"], s: ["second", "seconds"],
  inches: ["inch", "inches"], inch: ["inch", "inches"], ft: ["foot", "feet"], mi: ["mile", "miles"], yd: ["yard", "yards"],
  mm: ["millimeter", "millimeters"], cm: ["centimeter", "centimeters"], km: ["kilometer", "kilometers"], m: ["meter", "meters"],
  lbs: ["pound", "pounds"], lb: ["pound", "pounds"], oz: ["ounce", "ounces"], kg: ["kilogram", "kilograms"], mg: ["milligram", "milligrams"], g: ["gram", "grams"],
  tsp: ["teaspoon", "teaspoons"], tbsp: ["tablespoon", "tablespoons"], ml: ["milliliter", "milliliters"], mL: ["milliliter", "milliliters"],
  l: ["liter", "liters"], L: ["liter", "liters"], kcal: ["calorie", "calories"], cal: ["calorie", "calories"],
  hPa: ["hectopascal", "hectopascals"], mb: ["millibar", "millibars"],
};
const UNIT = Object.keys(UNITS).sort((a, b) => b.length - a.length).join("|");
const MONEY = { $: ["dollar", "dollars", "cent", "cents"], "€": ["euro", "euros", "cent", "cents"], "£": ["pound", "pounds", "penny", "pence"] };
const WINDS = { N: "north", S: "south", E: "east", W: "west", NE: "northeast", NW: "northwest", SE: "southeast", SW: "southwest" };
const MONTH = "Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?";
const DAY = "Mon|Tues?|Wed|Thu(?:rs?)?|Fri|Sat|Sun";
/** A number as it is written: 7, 1,200, 0.4. */
const NUMBER = "\\d{1,3}(?:,\\d{3})+(?:\\.\\d+)?|\\d+(?:\\.\\d+)?";

/** 54 becomes "fifty-four"; whole numbers below a trillion. */
export function cardinal(number) {
  if (number < 20) return ONES[number];
  if (number < 100) return TENS[Math.floor(number / 10)] + (number % 10 ? `-${ONES[number % 10]}` : "");
  for (const [size, name] of SCALES) {
    if (number >= size) return `${cardinal(Math.floor(number / size))} ${name}${number % size ? ` ${cardinal(number % size)}` : ""}`;
  }
  return "";
}

/** 31 becomes "thirty-first". */
export function ordinal(number) {
  const words = cardinal(number);
  const last = /[a-z]+$/.exec(words)[0];
  const ending = IRREGULAR[last] ?? (last.endsWith("y") ? `${last.slice(0, -1)}ieth` : `${last}th`);
  return words.slice(0, -last.length) + ending;
}

const digits = (text) => [...text].map((digit) => ONES[Number(digit)]).join(" ");

/** A number as it is written: "1,200", "0.4", "007". */
function say(written) {
  const [whole, after] = written.replace(/,/g, "").split(".");
  // Codes and what is too long for anybody to take in as an amount are told digit by digit.
  const words = whole.length > 12 || (whole.length > 1 && whole.startsWith("0")) ? digits(whole) : cardinal(Number(whole));
  return after === undefined ? words : `${words} point ${digits(after)}`;
}

/** 2026 becomes "twenty twenty-six", and 2005 "two thousand five". */
function sayYear(year) {
  if (year % 1000 < 10) return cardinal(year);
  const rest = year % 100;
  return `${cardinal(Math.floor(year / 100))} ${rest === 0 ? "hundred" : rest < 10 ? `oh ${ONES[rest]}` : cardinal(rest)}`;
}

function sayTime(hour, minute, half) {
  const minutes = minute === 0 ? "" : minute < 10 ? `oh ${ONES[minute]}` : cardinal(minute);
  if (half) {
    if (hour === 12 && minute === 0) return half.toUpperCase() === "A" ? "midnight" : "noon";
    return [cardinal(hour), minutes, `${half.toUpperCase()}M`].filter(Boolean).join(" ");
  }
  if (minute === 0) return hour === 0 ? "midnight" : hour <= 12 ? `${cardinal(hour)} o'clock` : `${cardinal(hour)} hundred`;
  return `${cardinal(hour)} ${minutes}`;
}

function sayMoney(sign, written, scale = "") {
  const [one, many, cent, cents] = MONEY[sign];
  const [whole, after] = written.replace(/,/g, "").split(".");
  if (scale) return `${say(written)} ${{ k: "thousand", m: "million", b: "billion" }[scale[0].toLowerCase()]} ${many}`;
  const parts = [];
  if (Number(whole) > 0 || !Number(after)) parts.push(`${cardinal(Number(whole))} ${Number(whole) === 1 ? one : many}`);
  const small = Number((after ?? "").padEnd(2, "0").slice(0, 2));
  if (small > 0) parts.push(`${cardinal(small)} ${small === 1 ? cent : cents}`);
  return parts.join(" and ");
}

/** What a fraction is called, or null for one that is more likely a date or a score. */
function sayFraction(whole, top, bottom) {
  const names = PARTS[bottom];
  if (!names || top < 1 || top >= bottom) return null;
  const amount = top === 1 ? names[0] : `${cardinal(top)} ${names[1]}`;
  if (whole) return `${cardinal(whole)} and ${top === 1 ? `${bottom === 8 ? "an" : "a"} ${amount}` : amount}`;
  return top === 1 ? `one ${amount}` : amount;
}

const month = (name) => MONTHS.find((full) => full.toLowerCase().startsWith(name.slice(0, 3).toLowerCase()));
const day = (name) => DAYS[name.toLowerCase()];

function rule(source, flags, replace) {
  return [new RegExp(source, flags), replace];
}

/** In this order: what holds a number inside something larger comes before the number by itself. */
const RULES = [
  [/[½⅓⅔¼¾⅕⅖⅗⅘⅙⅚⅛⅜⅝⅞]/g, (sign) => ` ${WRITTEN_FRACTIONS[sign]}`],
  // oneLine has made these plain already for a line of the glass; a text from elsewhere may still hold them.
  [/[\u2010-\u2013\u2212]/g, "-"],
  [/\s*\u2014\s*/g, ", "],
  [/[\u2018\u2019]/g, "'"],
  [/["\u201C\u201D*_`#|[\]{}<>\\]/g, " "],
  [/\s*[()]\s*/g, ", "],
  // The dot between the items of a row, and what it counts at the end.
  [/\s*[·•]\s*/g, ", "],
  [/\s*\+(\d+) more\b/g, (_, count) => `, and ${cardinal(Number(count))} more`],

  // Dates.
  [/\b(\d{4})-(\d{2})-(\d{2})\b/g, (all, year, at, date) => (MONTHS[at - 1] ? `${MONTHS[at - 1]} ${ordinal(Number(date))}, ${sayYear(Number(year))}` : all)],
  rule(`\\b(${DAY})\\s*-\\s*(${DAY})\\b\\.?`, "g", (_, from, to) => `${day(from)} to ${day(to)}`),
  [/\b(Mon|Tues?|Wed|Thu(?:rs?)?|Fri)\b\.?/g, (_, name) => day(name)],
  // "Sun" and "Sat" are words as well: they are days beside a date, a time, or a word that goes with a day.
  rule(`\\b(Sat|Sun)\\b\\.?(?=\\s*(?:,|:|$)|\\s+(?:at\\s+)?\\d|\\s+(?:${MONTH})\\b|\\s+(?:morning|afternoon|evening|night)\\b)`, "g", (_, name) => day(name)),
  [/\b((?:on|next|this|last|until|till|by|every|from|to|and|or)\s+)(Sat|Sun)\b/gi, (all, before, name) => (/^S/.test(name) ? before + day(name) : all)],
  rule(`\\b(${MONTH})\\.?\\s+(\\d{1,2})(?:st|nd|rd|th)?\\s*-\\s*(\\d{1,2})(?:st|nd|rd|th)?\\b`, "g", (_, name, from, to) => `${month(name)} ${ordinal(Number(from))} to ${ordinal(Number(to))}`),
  rule(`\\b(${MONTH})\\.?\\s+(\\d{1,2})(?:st|nd|rd|th)?(?:,?\\s+((?:19|20)\\d{2}))?\\b(?!:|\\s*[AaPp]\\.?[Mm]\\b)`, "g", (all, name, date, year) =>
    Number(date) >= 1 && Number(date) <= 31 ? `${month(name)} ${ordinal(Number(date))}${year ? `, ${sayYear(Number(year))}` : ""}` : all),
  rule(`\\b(\\d{1,2})\\s+(${MONTH})\\b\\.?(?:\\s+((?:19|20)\\d{2})\\b)?`, "g", (all, date, name, year) =>
    Number(date) >= 1 && Number(date) <= 31 ? `${month(name)} ${ordinal(Number(date))}${year ? `, ${sayYear(Number(year))}` : ""}` : all),
  [/\b(Jan|Feb|Apr|Aug|Sept?|Oct|Nov|Dec)\b\.?/g, (_, name) => month(name)],
  [/\b((?:in|of|since|until|by|from|year|January|February|March|April|May|June|July|August|September|October|November|December),?\s+)((?:19|20)\d{2})\b(?![,.]?\d)/gi, (_, before, year) => before + sayYear(Number(year))],

  // Times. What is left on a clock that runs down is no time of day.
  [/\b(\d{1,2}):(\d{2}):(\d{2})\b/g, (_, hours, minutes, seconds) => `${Number(hours)} h ${Number(minutes)} min ${Number(seconds)} s`],
  [/\b(\d{1,3}):([0-5]\d)(?=\s+(?:left|remaining|to go)\b)/g, (_, minutes, seconds) => (Number(seconds) ? `${Number(minutes)} min ${Number(seconds)} s` : `${Number(minutes)} min`)],
  [/\b(\d{1,2})(?::([0-5]\d))?\s*-\s*(\d{1,2})(?::([0-5]\d))?\s*([AaPp])\.?[Mm]\b\.?(?!\w)/g, (_, from, fromMinute, to, toMinute, half) =>
    `${fromMinute ? sayTime(Number(from), Number(fromMinute)) : cardinal(Number(from))} to ${sayTime(Number(to), Number(toMinute ?? 0), half)}`],
  [/\b(\d{1,2}):([0-5]\d)\s*([AaPp])\.?[Mm]\b(?:\.(?=\s+[a-z]))?/g, (_, hour, minute, half) => sayTime(Number(hour), Number(minute), half)],
  [/\b(\d{1,2})\s*([AaPp])\.?[Mm]\b(?:\.(?=\s+[a-z]))?/g, (all, hour, half) => (Number(hour) >= 1 && Number(hour) <= 12 ? sayTime(Number(hour), 0, half) : all)],
  [/\b([01]?\d|2[0-3]):([0-5]\d)\b/g, (_, hour, minute) => sayTime(Number(hour), Number(minute))],
  // Between two times said now, a dash that was there means "to".
  [/(o'clock|hundred|midnight|noon|[AP]M|[a-z])\s+-\s+(?=(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|noon|midnight)\b)/g, "$1 to "],
  [/(o'clock|hundred|midnight|noon|[AP]M)-(?=[a-z])/g, "$1 to "],

  // Telephone numbers, digit by digit, before a dash is taken for a range.
  [/\b(?:(\d{3})[-. ])?(\d{3})-(\d{4})\b/g, (_, area, first, last) => [area, first, last].filter(Boolean).map(digits).join(", ")],

  // Money.
  rule(`([$€£])\\s?(${NUMBER})\\s?-\\s?[$€£]?(${NUMBER})`, "g", (_, sign, from, to) => `${say(from)} to ${sayMoney(sign, to)}`),
  rule(`([$€£])\\s?(${NUMBER})(?:\\s?(k|K|M|B|thousand|million|billion)\\b)?`, "g", (_, sign, amount, scale) => sayMoney(sign, amount, scale)),

  // Fractions, and then what else is written with a stroke.
  [/\b(\d{1,2})\/7\b/g, (all, first) => (first === "24" ? "twenty-four seven" : all)],
  rule(`(?<![\\d/])(?<!\\d\\s)(\\d)/(\\d)\\s+(?:of an?\\s+)?(cup|pint|quart|gallon|pound|mile|teaspoon|tablespoon|in(?=\\.?(?:$|[,;]|\\s+of\\b))|${UNIT})\\b(?:\\.(?=\\s+[a-z]))?(?!\\w)`, "g", (all, top, bottom, unit) => {
    const amount = sayFraction(0, Number(top), Number(bottom));
    const one = unit === "in" ? "inch" : UNITS[unit]?.[0] ?? unit;
    const article = /^(?:hour|inch|ounce)/.test(one) ? "an" : "a";
    return amount ? `${amount === "one half" ? "half" : `${amount} of`} ${article} ${one}` : all;
  }),
  [/(?<![\d/])(?:(\d+)\s+)?(\d)\/(\d)(?![\d/])/g, (all, whole, top, bottom) => sayFraction(Number(whole ?? 0), Number(top), Number(bottom)) ?? all],
  [/\b(\d{1,2})\/10\b(?!\/)/g, (_, points) => `${cardinal(Number(points))} out of ten`],
  [/\b(\d{1,2})\/(\d{1,2})(?:\/((?:20)?\d{2}))?\b/g, (all, at, date, year) =>
    MONTHS[at - 1] && Number(date) >= 1 && Number(date) <= 31
      ? `${MONTHS[at - 1]} ${ordinal(Number(date))}${year ? `, ${sayYear(2000 + (Number(year) % 100))}` : ""}`
      : `${cardinal(Number(at))} out of ${cardinal(Number(date))}`],

  // Ranges: "54-60°", "2-3 cups".
  rule(`(?<![\\d-])(-?)(${NUMBER})(\\s?°\\s?[CF]?\\b|°)?\\s?-\\s?(?=\\d)`, "g", (_, minus, from) => `${minus}${from} to `),

  // Temperatures and other signs around a number.
  rule(`(?<![\\w.])-(?=(?:${NUMBER}))`, "g", "minus "),
  rule(`(${NUMBER})\\s?°\\s?([CF])?(?![A-Za-z])`, "g", (_, number, scale) =>
    `${say(number)} ${number === "1" ? "degree" : "degrees"}${scale === "C" ? " Celsius" : scale === "F" ? " Fahrenheit" : ""}`),
  rule(`(${NUMBER})\\s?%`, "g", (_, number) => `${say(number)} percent`),
  [/°/g, " degrees"],
  rule(`~\\s?(?=${NUMBER})`, "g", "about "),
  rule(`(?<!\\w)\\+(?=${NUMBER})`, "g", "plus "),
  [/\b(\d+)\s?[x×]\s?(?=\d)/g, (_, times) => `${cardinal(Number(times))} by `],
  [/\b(\d+)[x×](?!\w)/g, (_, times) => `${cardinal(Number(times))} times`],

  // Units. "m" is minutes beside hours or seconds, and "in" is inches only where no place or time can follow.
  [/\b(\d+)\s?h\s?(\d+)\s?m?\b(?!in)/g, "$1 h $2 min"],
  [/\b(\d+)\s?m\s?(?=\d+\s?s\b)/g, "$1 min "],
  rule(`(${NUMBER})\\s?(?:in\\b\\.?(?=\\s*(?:$|[,.;!?)]|of\\b))|")`, "g", "$1 inches"),
  rule(`( and (?:an? )?(?:two |three |five |seven )?(?:half|quarters?|thirds?|eighths?) )(${UNIT})\\b(?:\\.(?=\\s+[a-z]))?(?!\\w)`, "g", (_, amount, unit) => amount + UNITS[unit][1]),
  rule(`(${NUMBER})\\s?-?(${UNIT})(?![\\w/])(?:\\.(?=\\s+[a-z]))?`, "g", (_, number, unit) => `${say(number)} ${UNITS[unit][number === "1" ? 0 : 1]}`),

  // Abbreviations.
  [/\b([Ww]inds?(?: from the)?\s+|)(NE|NW|SE|SW)\b/g, (_, before, from) => before + WINDS[from]],
  [/\b([Ww]inds?(?: from the)?\s+)([NSEW])\b/g, (_, before, from) => before + WINDS[from]],
  [/\bw\/o\b\s*/g, "without "],
  [/\bw\/\s*/g, "with "],
  [/\be\.g\.,?/gi, "for example"],
  [/\bi\.e\.,?/gi, "that is"],
  [/\betc\b\.?/gi, "and so on"],
  [/\bapprox\b\.?/gi, "about"],
  [/\bvs\b\.?/gi, "versus"],
  [/\b(Appt|appt)\b\.?/g, (_, word) => (word[0] === "A" ? "Appointment" : "appointment")],
  [/\bDr\b\.?(?=\s+[A-Z])/g, "Doctor"],
  [/\bMr\b\.?(?=\s+[A-Z])/g, "Mister"],
  [/\bMrs\b\.?(?=\s+[A-Z])/g, "Missus"],
  [/\bMs\b\.?(?=\s+[A-Z])/g, "Miz"],
  [/\bNo\.\s?(?=\d)/g, "number "],
  [/\s*&\s*/g, " and "],
  [/\s*@\s*/g, " at "],
  [/\s*=\s*/g, " equals "],
  [/(\w)\s*\/\s*(?=\w)/g, "$1 or "],

  // What numbers are left.
  [/\b(\d{1,4})(?:st|nd|rd|th)\b/g, (_, number) => ordinal(Number(number))],
  rule(`(${NUMBER})(?=[A-Za-z])`, "g", (_, number) => `${say(number)} `),
  rule(NUMBER, "g", (number) => say(number)),
];

/**
 * One line of the glass in words, without a full stop at its end unless it had one.
 *
 * @param {string} text
 */
export function inWords(text) {
  let words = String(text ?? "").replace(/[\p{Extended_Pictographic}\u{FE0F}\u{200D}]/gu, (sign) => (/[\d#*©®™]/.test(sign) ? sign : " "));
  for (const [pattern, replacement] of RULES) words = words.replace(pattern, replacement);
  return words
    .replace(/\s+/g, " ")
    .replace(/\s+([,.;:!?])/g, "$1")
    .replace(/([,;:])(?:\s*[,;:])+/g, "$1")
    .replace(/,\s*([.!?])/g, "$1")
    .replace(/^[\s,;:.]+|[\s,;:-]+$/g, "");
}

function sentence(text) {
  const words = inWords(text);
  if (!words) return "";
  const begun = words.charAt(0).toUpperCase() + words.slice(1);
  return /[.!?]$/.test(begun) ? begun : `${begun}.`;
}

/**
 * All that is said of an answer: its line, then each of its rows as a short
 * sentence with its label in front, "Nine o'clock, Dentist."
 *
 * @param {{ reply: string, details?: { label?: string, text: string }[] }} answer
 * @returns {string} "" when there is nothing to say
 */
export function spokenAnswer({ reply, details = [] }) {
  const rows = details.map(({ label = "", text }) => sentence([inWords(label), inWords(text)].filter(Boolean).join(", ")));
  return [sentence(reply), ...rows].filter(Boolean).join(" ");
}
