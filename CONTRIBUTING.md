# How to help

## Report a wrong finding

This helps the most. Open an [issue](https://github.com/dayangac/freppy/issues) and say what freppy claimed, what is true and how you know, for example the page in the datasheet. Add the report (`freppy report` and the id of the check) and the smallest design that shows it. Issues are public, so leave out what must stay private. A mistake that freppy missed is just as useful.

## Work on the code

```
git clone https://github.com/dayangac/freppy
cd freppy
uv sync
npm --prefix gui ci
npm --prefix gui run build
uv run freppy gui boards
```

Run the tests before you send a change. They call no model and cost nothing.

```
uv run pytest -q -n 4 --dist loadfile
npm --prefix gui test
```

`uv build --wheel` makes one file in `dist` that others can install without Node.js. More: [the plan](docs/PLAN.md), [the interface](docs/API.md), [the page](gui/README.md) and [its shared pieces](docs/features/kit.md).
