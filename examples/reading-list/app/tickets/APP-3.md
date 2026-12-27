# APP-3: Add keyboard navigation

Let someone move through the list without a mouse.

Edit only `features/keys.js`. Define:

```js
globalThis.nextIndex = (key, index, count) => /* the new index */;
```

- `index` is the selected row, or `-1` when nothing is selected. `count` is the
  number of rows on show.
- `ArrowDown` and `ArrowUp` move one row and stop at the ends.
- With nothing selected, `ArrowDown` goes to the first row and `ArrowUp` to the last.
- `Home` goes to the first row and `End` to the last.
- Any other key returns `index` unchanged. An empty list always returns `-1`.

Done when `node checks/check.js APP-3` passes and the change is committed.
