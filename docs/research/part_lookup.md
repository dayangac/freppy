# Online part lookup: proposal

Status: proposal, 2026-12-29. Nothing here is built. It needs the user's decision, because it would send part numbers from a design to an outside service.

## Problem

Many checks need the datasheet. Without it, a part is reported as "no datasheet facts" and its pinout, limits and requirements are not checked.

Today a datasheet comes from two places: a PDF the user puts in `datasheets/`, or the link in the design. Links often fail:

| Measured | Result |
|---|---|
| 12 manufacturer product pages | 5 gave the right datasheet, 4 refused the download (HTTP 403), 3 did not lead to the right one |
| Two real boards | 1 of 3 parts and 0 of 2 parts got facts |

A lookup by part number would help when the link is missing, dead or points to a web page.

## What leaves the computer

**Sent:** the manufacturer part number, one request per part, with the user's own API key.

**Never sent:** the design's name, file names or paths, reference designators, quantities, nets, values that are not part numbers, findings, or anything about the user beyond their key.

**What the service still learns:**
- Which parts one account and one internet address looked up, and when. Parts requested together are probably on the same board. Someone who knows the field could guess the product type from the list.
- The key ties these requests to the user's account with the service.

Sending the requests slowly or in random order would not hide this, so the product should state it instead of claiming the lookup is anonymous.

The site that hosts the PDF also sees a download from the user's address. That already happens today for links in the design.

## How the user controls it

1. **Off by default.** Turned on for one run with `--lookup-parts`. No setting turns it on for every run.
2. **The exact list is shown first.** The user sees each part number and the name of the service, can remove entries, and must approve. Without approval nothing is sent. In a run with nobody to ask, the lookup is skipped and the report says so.
3. **Only missing parts are listed.** A part with a PDF in `datasheets/`, a working link or a cached answer is not sent.
4. **Each part is sent once.** Answers are cached, including "not found".
5. **The report names the parts that were sent.**

Values that do not look like a part number, such as `10k` or `Sensor board rev B`, are never put on the list. A value can hold a private name, so only the MPN field is used by default. A value is offered separately, unticked, when the MPN field is empty.

## Which service

Use one distributor API with the user's own key. Do not scrape distributor websites and do not ship a shared key. The figures below come from a first search, not from a test with a key.

| Service | Known | Still to confirm |
|---|---|---|
| Digi-Key Product Information v4 | [Limits per minute and per day; too many requests returns 429](https://developer.digikey.com/documentation) | Whether a login in the browser is needed (sources disagree), the exact limits, the datasheet field, the rules on keeping results |
| Mouser Search API | [30 calls a minute, 1,000 a day, key by request form](https://www.mouser.com/api-search/). [Key is for one application and must not be shared; data must be attributed to Mouser](https://www.mouser.com/apiterms/) | A [third-party guide](https://www.claudemarket.ai/skills/aklofas/kicad-happy/mouser) says its datasheet links refuse scripted downloads |
| Nexar (Octopart) | [Plans count matched parts; the evaluation plan lists 100](https://nexar.com/compare-plans), while the [FAQ says 1,000 for life](https://support.nexar.com/support/solutions/articles/101000497890-frequently-asked-questions) | Whether the free plan includes datasheets |

**Recommendation:** try Digi-Key first. If the report about Mouser's links is right, Mouser would give a link that the product cannot download, and Nexar's free allowance is small. Before any code is written, read the terms on caching and automated use, and test the 12 products above with a real key. If fewer than about half of the missing datasheets arrive, the feature is not worth its privacy cost.

## How results are handled

The answer is untrusted, like any link in a design.

- Only the datasheet link is used. Descriptions, parameters and pin data from the service are ignored, so every fact still cites a page of the datasheet.
- The returned part number must match the requested one. A near match is not used.
- The link goes through the existing download rules: http or https only, private addresses refused, redirects checked again, limits on size and time, and a check that the file is a PDF.
- The PDF must name the part and look like a datasheet, as for links today.
- A site that refuses the download is not worked around. The report gives the link so that the user can save the file into `datasheets/`.

The key is read from an environment variable. It is never written to the workspace, the log or the report, and never passed to the model.

## What it would and would not fix

- **Probably fixes:** common parts whose link is missing or leads to a web page.
- **Does not fix:** manufacturers that refuse automated downloads, even when the link is right. On one of the real boards the LED maker does this.
- **Does not fix:** modules without a PDF datasheet, such as the XIAO boards.
- **Does not fix:** parts without a part number in the design.

## Alternative that sends nothing

The report already lists each missing datasheet and the file name to add, for example `datasheets/TPS62160.pdf`. This always works, but the user has to do it by hand. A middle step would be a printed search link per part that the user can open: the product still sends nothing itself.

## Work needed if approved

| Part | Change |
|---|---|
| Shared contract | `RunConfig.lookup_parts: bool = False`, and an approval request that carries the list of part numbers |
| Command line | `--lookup-parts` |
| Interface | Show the list, allow removal, approve or skip |
| `src/freppy/review` | One client for the service, called after the folder and the link have failed |
| Tests | Nothing is sent when the option is off or approval is missing; only part numbers appear in the request; a wrong part number in the answer is refused; the key never appears in logs |

## Decisions for the user

1. May part numbers be sent to an outside service at all, given what it still learns?
2. If yes, is Digi-Key acceptable, with a key from the user's own account?
