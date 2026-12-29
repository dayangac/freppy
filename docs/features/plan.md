# Plan before a build

After a build request the chat shows one page and stops: what will be built, supplies, size, layers, connectors, parts, assumptions, open questions, cost and time. Nothing is built until you press "Build this". The plan itself costs money, usually $0.03 to $0.07 with claude-sonnet-5-5.

## Use

- Click a line to change it. Enter saves, Escape does not. Your value wins over the model's.
- "Build this" approves and starts the build of that plan in one step. "Not now" puts it aside, as long as nothing is built.
- No other message starts a build by itself. A typed plain yes, such as "yes, go", builds the plan after a check that you asked for it. A yes with a change, such as "yes, but 5 A", never builds the old plan.
- A current is one number, such as 2 A, 1,5 A or 900 mA. Ranges, sums and 1,500 are refused.
- Settings, "Build without asking" skips the plan. It is off for new users.

In `freppy chat` the plan is shown as short text. `/build` starts the plan that was shown last and `/no` puts it aside. If the plan was changed on the page since, `/build` first shows it again. To change a plan there, say what; that makes a new plan.

```
freppy plan "A splitter for 12 V LED strips, 3 A" --out plan.json
freppy build --plan plan.json
```

## What each mark means

| Mark | Meaning |
| --- | --- |
| you said | Code found the number in your text, or you typed it into the plan |
| datasheet, page | From a datasheet page that is already in the cache |
| assumed | Everything else |

## What code checks

- **Dangers in the words and the numbers:** mains, vehicle supply, lithium cells, motors and relays, long cables, and a supply current that nobody gave. Each becomes a question or a warning. The word list is English. The model's own English plan text is read too, which helps with other languages.
- **Parts:** a part number that the KiCad library lacks becomes a question with the nearest part of the same pins.
- **At most three questions**, each with a proposed answer. Questions beyond that are listed as assumptions.

## Cost

"Usually" is the median of the 12 finished builds closest in part count, out of 40 recorded builds with claude-sonnet-5-5 and your own builds in the workspace. The page names the number of builds.

The build makes no new call once the limit is reached. A call that is running then still ends and is paid, so a build can pass the limit by about $0.09, the dearest call measured. If the price of a model is unknown, the page says so and shows calls and tokens.

## What the build takes over

- The approved plan replaces the first step of the build, so the model is not asked for it again.
- Your decisions stand in the description that every later step reads.
- The current of each supply is the least that its net must carry. A proposed current that you leave as it is counts too, and is marked as proposed. The track width and the check of the finished copper follow from it.

After the build the card compares planned and built: size, layers, parts, copper for each supply, cost. A supply says "not checked" if its net was not found or the copper rule had nothing to judge.

## Measured

Six descriptions, claude-sonnet-5-5, 2026-12-29:

| Board | Plan alone | First step it replaces |
| --- | --- | --- |
| power splitter | $0.034 | $0.028 |
| clock | $0.033 | $0.026 |
| motor driver | $0.047 | $0.042 |
| battery charger | $0.053 | $0.041 |
| buttons | $0.057 | $0.019 |
| data logger | $0.070 | $0.053 |

Three of six stay under the goal of $0.05. A plan that is approved adds about $0.01 to $0.04 to the build.

**Would the plan have shown what later went wrong?** In one board of six. The recorded build of the battery charger stopped because the library lacks the switch SS-12D00; one plan named that part and proposed SW_SPDT_PCM12. Two later plans of the same board chose a generic switch, so the question did not come up again. No plan foretold thin supply tracks: the splitter's 3 A stood there as "you said", which was right. That fault is covered by the copper rule above, not by reading the plan. This is one hit in six boards, read by the author of the feature, so it is a trial and no proof of use.

**A typed current reaches the copper.** The splitter was built twice with scripted model answers that always said 3 A, with the real library, router and KiCad. A separate reader of the board file found the widest track that joins all +12 V terminals:

| Typed | Track | IPC-2221, 20 °C rise |
| --- | --- | --- |
| 3 A | 1.1 mm | 3.5 A |
| 5 A | 1.9 mm | 5.2 A |

Ground at 5 A is joined by 1.85 mm (5.1 A). The reader does not follow copper areas, so it gives no figure for ground at 3 A.

## Limits

- The plan reads the description once and does not judge whether the circuit is right.
- Cost and time rest on small boards built with one model. For another model the page says so.
- One plan makes one board. A new request makes a new plan.
- Plans cannot name proven circuit blocks yet.
