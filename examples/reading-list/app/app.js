// Connects the page to the three features. Each ticket fills in one file in
// features/, so nobody needs to edit this one. A control stays off until its
// feature exists.
const $ = id => document.getElementById(id);
let selected = -1;

$("filter").disabled = !globalThis.filterBooks;
$("filter").placeholder = globalThis.filterBooks ? "Filter by title or author" : "Filter: not built yet";
$("sort").disabled = !globalThis.sortBooks;
if (globalThis.sortBooks) $("sort").value = globalThis.defaultSort;
$("hint").textContent = globalThis.nextIndex
  ? "Use the arrow keys, Home and End to move. Press Enter to mark a book as read."
  : "Keyboard navigation: not built yet";

function visibleBooks() {
  let list = globalThis.books;
  if (globalThis.filterBooks) list = globalThis.filterBooks(list, $("filter").value);
  if (globalThis.sortBooks) list = globalThis.sortBooks(list, $("sort").value);
  return list;
}

function draw() {
  const list = visibleBooks();
  selected = Math.min(selected, list.length - 1);
  $("count").textContent = `${list.length} of ${globalThis.books.length} books`;
  $("books").replaceChildren(...list.map((book, index) => {
    const row = document.createElement("li");
    const title = document.createElement("span");
    const about = document.createElement("small");
    row.setAttribute("role", "option");
    row.setAttribute("aria-selected", index === selected);
    row.classList.toggle("done", book.done);
    title.textContent = book.title;
    about.textContent = `${book.author}, ${book.year}`;
    row.append(title, about);
    return row;
  }));
}

$("filter").addEventListener("input", draw);
$("sort").addEventListener("input", draw);
document.querySelector("form").addEventListener("submit", event => event.preventDefault());
document.addEventListener("keydown", event => {
  if (!globalThis.nextIndex || event.target === $("sort")) return;
  const list = visibleBooks();
  if (event.key === "Enter" && list[selected]) {
    list[selected].done = !list[selected].done;
  } else {
    // In the filter box, Home and End move the text cursor.
    if (event.target === $("filter") && !event.key.startsWith("Arrow")) return;
    const next = globalThis.nextIndex(event.key, selected, list.length);
    if (next === selected) return;
    selected = next;
  }
  event.preventDefault();
  draw();
});
draw();
