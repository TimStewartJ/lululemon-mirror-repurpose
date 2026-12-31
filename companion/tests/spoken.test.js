import assert from "node:assert/strict";
import test from "node:test";
import { cardinal, inWords, ordinal, spokenAnswer } from "../src/spoken.js";

const tables = {
  "dates and days": [
    ["Your alarm is set for Dec 31.", "Your alarm is set for December thirty-first."],
    ["Thu, Jan 1 at 7:05 AM", "Thursday, January first at seven oh five AM"],
    ["Oct 3, 2026", "October third, twenty twenty-six"],
    ["3 October 2005", "October third, two thousand five"],
    ["December 22nd", "December twenty-second"],
    ["2026-12-31", "December thirty-first, twenty twenty-six"],
    ["12/31", "December thirty-first"],
    ["Mon-Fri", "Monday to Friday"],
    ["Dec 24-26", "December twenty-fourth to twenty-sixth"],
    ["Open Sat and Sun", "Open Sat and Sunday"],
    ["Rain on Sat", "Rain on Saturday"],
    ["Sun 3 PM", "Sunday three PM"],
    ["Sun and clouds until May", "Sun and clouds until May"],
    ["You may march on", "You may march on"],
    ["In 2026", "In twenty twenty-six"],
    ["Since 1999", "Since nineteen ninety-nine"],
  ],
  "times": [
    ["It is 7:12.", "It is seven twelve."],
    ["6:00 PM", "six PM"],
    ["9:30 a.m. tomorrow", "nine thirty AM tomorrow"],
    ["12:00 PM", "noon"],
    ["12:30 AM", "twelve thirty AM"],
    ["at 3 PM.", "at three PM."],
    ["15:30", "fifteen thirty"],
    ["15:00", "fifteen hundred"],
    ["09:00", "nine o'clock"],
    ["00:00", "midnight"],
    ["9-10 AM", "nine to ten AM"],
    ["1:30-3 PM", "one thirty to three PM"],
    ["9:00 AM - 5:00 PM", "nine AM to five PM"],
    ["9:00-17:00", "nine o'clock to seventeen hundred"],
    ["4:32 left on the pasta timer", "four minutes thirty-two seconds left on the pasta timer"],
  ],
  "weather": [
    ["Clear, 62° now. High 91°, no rain.", "Clear, sixty-two degrees now. High ninety-one degrees, no rain."],
    ["-3°C tonight", "minus three degrees Celsius tonight"],
    ["It feels like 48°F", "It feels like forty-eight degrees Fahrenheit"],
    ["54-60°", "fifty-four to sixty degrees"],
    ["54°-60°", "fifty-four to sixty degrees"],
    ["-5 to -1°", "minus five to minus one degree"],
    ["95% chance of rain", "ninety-five percent chance of rain"],
    ["Wind NW 10-15 mph", "Wind northwest ten to fifteen miles per hour"],
    ["Wind N 1 mph", "Wind north one mile per hour"],
    ["0.4 in of rain", "zero point four inches of rain"],
    ["Rain likely by 3 PM", "Rain likely by three PM"],
  ],
  "amounts": [
    ["1 1/2 cups of flour", "one and a half cups of flour"],
    ["1½ tsp salt", "one and a half teaspoons salt"],
    ["3/4 cup of milk", "three quarters of a cup of milk"],
    ["1/2 tsp", "half a teaspoon"],
    ["1/4 in.", "one quarter of an inch."],
    ["Half of it, or 2/3", "Half of it, or two thirds"],
    ["2 tbsp & 1 oz", "two tablespoons and one ounce"],
    ["Bake at 350° for 1 1/4 hours.", "Bake at three hundred fifty degrees for one and a quarter hours."],
    ["2-3 cups", "two to three cups"],
    ["1,200 calories", "one thousand two hundred calories"],
    ["500 ml", "five hundred milliliters"],
    ["5 in the morning", "five in the morning"],
    ["5 km", "five kilometers"],
    ["1h 20m", "one hour twenty minutes"],
    ["10m 30s", "ten minutes thirty seconds"],
    ["45 min", "forty-five minutes"],
    ["7/10", "seven out of ten"],
    ["24/7", "twenty-four seven"],
  ],
  "prices": [
    ["It costs $3.50.", "It costs three dollars and fifty cents."],
    ["$1", "one dollar"],
    ["$0.99", "ninety-nine cents"],
    ["$20-30", "twenty to thirty dollars"],
    ["€5", "five euros"],
    ["$1.2 million", "one point two million dollars"],
  ],
  "abbreviations and signs": [
    ["Dr. Smith & Mrs. Lee", "Doctor Smith and Missus Lee"],
    ["Fruit, e.g. apples", "Fruit, for example apples"],
    ["Eggs, milk, etc.", "Eggs, milk, and so on"],
    ["Pasta w/ cheese", "Pasta with cheese"],
    ["Yes and/or no", "Yes and or or no"],
    ["Buy milk · Call the bank +2 more", "Buy milk, Call the bank, and two more"],
    ["~5 people", "about five people"],
    ["2x a day", "two times a day"],
    ["The 3rd one", "The third one"],
    ["Call 555-1234", "Call five five five, one two three four"],
    ["Code 0042", "Code zero zero four two"],
    ['Added "milk" (2%)', "Added milk, two percent"],
    ["Happy birthday 🎉", "Happy birthday"],
    ["It's Sam's well-known A-list", "It's Sam's well-known A-list"],
  ],
};

for (const [name, table] of Object.entries(tables)) {
  test(`${name} are said in words`, () => {
    for (const [written, said] of table) {
      assert.equal(inWords(written), said, written);
      assert.doesNotMatch(inWords(written), /[\d°%$/·]/, written);
    }
  });
}

test("numbers and their places in a row", () => {
  assert.deepEqual([0, 13, 40, 99, 100, 1905, 1_000_001].map(cardinal), [
    "zero", "thirteen", "forty", "ninety-nine", "one hundred", "one thousand nine hundred five", "one million one",
  ]);
  assert.deepEqual([1, 2, 3, 5, 12, 20, 21, 30, 100].map(ordinal), [
    "first", "second", "third", "fifth", "twelfth", "twentieth", "twenty-first", "thirtieth", "one hundredth",
  ]);
});

test("an answer is its line and then its rows, as short sentences", () => {
  assert.equal(
    spokenAnswer({
      reply: "Three things on your list",
      details: [{ label: "9:00", text: "Dentist" }, { label: "", text: "Buy milk" }, { label: "Fri", text: "Call Sam at 4:30 PM." }],
    }),
    "Three things on your list. Nine o'clock, Dentist. Buy milk. Friday, Call Sam at four thirty PM.",
  );
  assert.equal(
    spokenAnswer({
      reply: "Good morning",
      details: [
        { label: "Weather", text: "Clear, 62° now. High 91°, 40% chance of rain." },
        { label: "Today", text: "Dentist 3:00 PM · Start dishwasher 9:00 PM +2 more" },
        { label: "Missed", text: "Water the plants, 2 hours ago" },
      ],
    }),
    "Good morning. Weather, Clear, sixty-two degrees now. High ninety-one degrees, forty percent chance of rain. " +
      "Today, Dentist three PM, Start dishwasher nine PM, and two more. Missed, Water the plants, two hours ago.",
  );
  assert.equal(spokenAnswer({ reply: "Which list do you mean?" }), "Which list do you mean?");
  assert.equal(spokenAnswer({ reply: "Timer set: 10 minutes" }), "Timer set: ten minutes.");
  assert.equal(spokenAnswer({ reply: "" }), "");
});
