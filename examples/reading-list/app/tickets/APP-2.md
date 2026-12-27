# APP-2: Add sorting

Let someone choose the order of the list.

Edit only `features/sort.js`. Define:

```js
globalThis.sortBooks = (books, order) => /* a new array */;
globalThis.defaultSort = /* "listed" or "title" */;
```

- `order` is `"listed"`, `"title"`, `"author"` or `"year"`.
- `"listed"` keeps the order the books came in. `"year"` puts the oldest first.
- `"author"` goes from A to Z by the name as it's shown, so "Bram Stoker" comes
  before "Jane Austen".
- When sorting by title, skip a leading "The" or "A": "The Time Machine" goes under T for Time.
- Books that tie keep the order they came in.
- Don't change the array you were given.

**The person decides:** which order should the list open in, `"listed"` or
`"title"`? Ask through the coordinator, with a recommendation. Don't choose for
them. You can build the rest while you wait.

Done when `node checks/check.js APP-2` passes and the change is committed.
