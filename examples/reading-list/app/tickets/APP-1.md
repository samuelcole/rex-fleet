# APP-1: Add filtering

Let someone type in the filter box to narrow the list.

Edit only `features/filter.js`. Define:

```js
globalThis.filterBooks = (books, query) => /* a new array */;
```

- Keep books whose title or author contains the query.
- Ignore upper and lower case, and spaces around the query.
- An empty query keeps every book.
- Keep the order, and don't change the array you were given.

Done when `node checks/check.js APP-1` passes and the change is committed.
