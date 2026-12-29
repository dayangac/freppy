# Shared pieces for feature tabs

`gui/src/ui/kit.tsx`: `Toolbar`, `Segmented`, `NumberField`, `Select`, `Check`, `FileDrop`, `Table`, `Download`, `Notice`, `Empty`, `Loading`, `Failed`, `Keys`.
`gui/src/lib/use-load.ts`: `useLoad`. `gui/src/lib/selection.ts`: `useSelection`, `selectPart`, `selectNet`, `clearSelection`.
Examples: `npm run mock`, then open `#/kit`.

| Piece | Use |
|---|---|
| `<Toolbar label end>` | the row of controls above a view; `end` stays at the right |
| `<Segmented label value options onPick>` | two to four choices; `options` is `[value, label][]` |
| `<NumberField label unit value min max step onChange>` | `onChange` gets only valid numbers; comma and arrow keys work |
| `<Select label value options onPick hideLabel>` | more than four choices |
| `<Check label checked onChange>` | one thing on or off |
| `<FileDrop label hint accept folder busy onFiles>` | click or drop; gives `{file, path}[]`. Check size and type again on the server |
| `<Table label columns rows keyOf picked onPick empty>` | `columns` is `{key, label, cell, number?, sort?}[]`; the first column names the row |
| `<Download url name body primary>` | with progress and cancel; `body` makes it a POST; errors of the server are shown |
| `<Notice kind title action>` | `info`, `warning` or `fault`, always with its own mark |
| `<Empty action>`, `<Loading>`, `<Failed error onRetry>` | the three states of a view; `Loading` waits 0.25 s before it shows |
| `<Keys keys="mod+k">` | a key as it is printed on this computer |

## Loading data

```tsx
const { data, error, retry } = useLoad(`make ${JSON.stringify(source)}`, () => featureJson<Plan>(featureUrl('make', '/plan', sourceQuery(source))))
if (error) return <Failed error={error} onRetry={retry} />
if (!data) return <Loading>Planning the cuts</Loading>
```

The key names what is loaded. A new key loads again and drops late answers of the old one; `null` waits.

## Tabs

The order is in `gui/src/lib/tabs.ts`. Board, FRep, Circuit, Findings and Layouts stay in the row, then the tab last taken from "More". A tab that is not listed there goes before Report. Labels are one word.

Load a tab only when it is opened, and keep `index.tsx` small:

```tsx
import { lazy } from 'react'
import type { Feature } from '../registry'

export const feature: Feature = { id: 'make', label: 'Make', Tab: lazy(() => import('./Tab')) }
```

`Tab.tsx` has a default export and imports its own styles. The panel shows "Opening" meanwhile. If a tab throws, the panel says so and offers another try; the rest of the page goes on. `Page` works the same way.

## The chosen part or net

One part or one net is chosen at a time, and it is the same in every tab.

```tsx
const { ref, net } = useSelection()
selectPart('U1')   // also ends the choice of a net
selectNet('VCC')
clearSelection()
```

- The Board, FRep and Circuit tabs work this way: a click on a pad chooses its part, a second click the net of that pad, a click on copper its net.
- `chosenIn(design, selection)` in `lib/chosen.ts` gives the part, the net and a `Focus` for this design.
- Clicking a part or net calls `selectPart` or `selectNet`; Escape clears it.
- Show the choice with `var(--pick)`, and never keep a copy of it in the tab.
- The name may be missing in the design that is shown now. Then show nothing as chosen, and do not clear it.
- More than one part at a time, as for moving a group, is the tab's own matter.

## Commands

`useCommands(title, () => commands, mark, order)` in `lib/commands.ts` adds actions to the palette (Cmd-K) while the view is open. A command is `{id, label, hint?, keys?, run}`. `mark` is a string that changes whenever the list does. Every tab, chat, board, part and net is in the palette already.
