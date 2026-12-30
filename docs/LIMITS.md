# Limits, safety, cost and your data

No board from the present version has been made yet. The milled Hall effect sensor came from the first one, and the Tx and Rx labels of its connector are wrong.

## What it cannot do

- **It cannot promise that a circuit works.** A board can pass every check and still be wrong. Read the circuit before you pay for a board.
- **It is not made for** high-speed or radio circuits, or for more than four copper layers.
- **It does not know every part.** If KiCad's library lacks one, the build may stop.
- **It answers differently each time.** The same description can give a good board once and a poor one the next time.
- **It was tried on a Mac only.** Windows and Linux are untested.
  - Windows: Ctrl-C ends a build at once instead of keeping the best board so far. Whether the programs of the models start is not known, nor whether KiCad's parts are found if KiCad was installed for one user only.
  - Linux: KiCad from Flatpak is not found. Filling copper areas needs the `pcbnew` module in the Python of the system.

## Safety

- **Mains voltage needs an expert.** freppy cannot judge whether such a board is safe. No warning does not mean no danger. Lithium cells and parts that get hot need care too.
- **First power-on:** use a supply with a current limit, and measure first. The Bring-up sheet says where.
- **Milling and lasers:** speeds and depths are starting values. Check them for your machine, tool and material, and stay beside the machine. Wear eye protection and keep the dust out of your lungs.
- **Ordering:** freppy never orders, uploads or pays for anything. Look at the files in the board house's own viewer before you pay.

## Where your data goes

- Designs, chats and results stay on your computer, in the folder `.freppy` inside your workspace. The page is open only to your own computer.
- What you write, the circuit, its parts and datasheet text go to the model that you chose, and only when you chat, plan, build or check. With a model on your own computer they stay there.
- A check downloads datasheets from the addresses in your design, so those sites see a visit from you.
- "Open in mods" hands a picture of the board to that website, only when you press it.
- Settings are in `~/.config/freppy`. Passwords and keys are never stored.

## What costs money

freppy is free. Only calls to a model cost money, or use up what your account with its company includes.

| Free | Asks the model |
|---|---|
| The demo, looking at boards, the free checks (`freppy ci`, `freppy watch`) | Chat |
| Editing, finishing routes, swapping parts, laying out a built board again | A plan: usually $0.03 to $0.07 |
| Order files, files for a mill, schematics, comparing versions | A build: $0.07 to $0.93 for a finished board in our tests |
| Bring-up sheet, plug check, firmware check | A full check: $0.30 on average for 15 test boards, with an older version |

These prices were measured with `claude-sonnet-5-5`. Other models differ. Each chat, check and build has a limit, $5 unless you change it. A call that is already running can go a little over it.
