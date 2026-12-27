// Acceptance checks. Run one ticket's with: node checks/check.js APP-1
// With no ticket, run all three and check that they work together.
const assert = require("node:assert/strict");
const path = require("node:path");
const load = file => require(path.join(__dirname, "..", file));
load("books.js");
for (const name of ["filter", "sort", "keys"]) load(`features/${name}.js`);
const { books, filterBooks, sortBooks, nextIndex, defaultSort } = globalThis;
const before = JSON.stringify(books);
const titles = list => list.map(book => book.title);

const checks = {
  "APP-1": () => {
    assert.deepEqual(titles(filterBooks(books, "austen")), ["Emma", "Persuasion"]);
    assert.deepEqual(titles(filterBooks(books, "  THE ")), ["The Time Machine", "The War of the Worlds"]);
    assert.deepEqual(titles(filterBooks(books, " ")), titles(books));
    assert.deepEqual(filterBooks(books, "no such book"), []);
  },
  "APP-2": () => {
    assert.deepEqual(titles(sortBooks(books, "listed")), titles(books));
    assert.deepEqual(titles(sortBooks(books, "title")), [
      "Dracula", "Emma", "Frankenstein", "Middlemarch", "Persuasion",
      "A Room with a View", "The Time Machine", "The War of the Worlds",
    ]);
    assert.deepEqual(sortBooks(books, "year").map(book => book.year), [1815, 1817, 1818, 1871, 1895, 1897, 1898, 1908]);
    const byAuthor = sortBooks(books, "author");
    assert.deepEqual(byAuthor.map(book => book.author), [
      "Bram Stoker", "E. M. Forster", "George Eliot", "H. G. Wells", "H. G. Wells",
      "Jane Austen", "Jane Austen", "Mary Shelley",
    ]);
    assert.deepEqual(titles(byAuthor.filter(book => book.author === "H. G. Wells")), ["The Time Machine", "The War of the Worlds"]);
    assert.deepEqual(titles(byAuthor.filter(book => book.author === "Jane Austen")), ["Emma", "Persuasion"]);
    assert.ok(["listed", "title"].includes(defaultSort), "Set defaultSort to the person's choice");
  },
  "APP-3": () => {
    for (const [key, index, count, expected] of [
      ["ArrowDown", -1, 8, 0], ["ArrowDown", 0, 8, 1], ["ArrowDown", 7, 8, 7],
      ["ArrowUp", -1, 8, 7], ["ArrowUp", 3, 8, 2], ["ArrowUp", 0, 8, 0],
      ["Home", 5, 8, 0], ["End", 2, 8, 7], ["x", 4, 8, 4],
      ["ArrowDown", -1, 0, -1], ["End", 3, 0, -1], ["x", 3, 0, -1],
    ]) assert.equal(nextIndex(key, index, count), expected, `${key} from ${index} of ${count}`);
  },
  "All together": () => {
    const list = sortBooks(filterBooks(books, "wells"), "title");
    assert.deepEqual(titles(list), ["The Time Machine", "The War of the Worlds"]);
    assert.equal(list[nextIndex("End", -1, list.length)].title, "The War of the Worlds");
  },
};

const only = process.argv[2]?.toUpperCase();
if (only && !checks[only]) {
  console.error(`No such ticket: ${only}`);
  process.exit(2);
}
for (const [name, check] of Object.entries(checks)) {
  if (only && name !== only) continue;
  try {
    check();
    assert.equal(JSON.stringify(books), before, "The original list was changed");
    console.log(`pass  ${name}`);
  } catch (error) {
    process.exitCode = 1;
    console.log(`FAIL  ${name}: ${error.message}`);
  }
}
