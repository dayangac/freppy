# Watch

`freppy watch DESIGN` and the page "Watch" run the free checks each time you save in KiCad, and show what is new and what is gone since the save before. Costs nothing.

```
freppy watch board.kicad_pro          # until Ctrl-C
freppy watch board.kicad_pro --json   # one JSON object per save
```

In the page, switch on "Check on every save". In the chat: "watch this board".

- freppy only reads your files. It copies them to a temporary folder and checks the copy, so KiCad is never blocked.
- It looks twice a second at the time and size of the files, and waits until nothing was written for 0.7 s. KiCad saves the board, schematic and project one after the other; that counts as one save.
- Lock files, autosaves and temporary files do not count.
- A half-written or missing file is tried again for 10 s, then the page says so and the watch goes on.
- A save that changes nothing keeps the last news.
- New limits in `freppy.toml` are checked at once, like a save.
- A design that was renamed, moved or deleted is shown as gone. It stays in the list of the page until you switch it off, and is watched again if it comes back.
- A server watches up to 4 designs, those that are gone included. The watch ends with the server.

## Measured

Apple silicon, KiCad 9.0.7. Three saves per board by KiCad's own Python; the time runs from the write of the file to the result.

| Board | File | Save to result | CPU while idle |
|---|---|---|---|
| Built board | 135 kB | 1.7 to 1.9 s | 0.03% |
| Arduino Mega template | 71 kB | 1.6 to 1.7 s | 0.03% |
| BeagleBone cape template | 46 kB | 1.6 to 1.8 s | 0.03% |
| Public board, 348 parts | 5.9 MB | 6.3 to 7.7 s | 0.10% |

CPU is a share of one core over 30 s.

Trial: the saves came from KiCad's Python and from file replacement in tests. Saving by hand in the KiCad window has not been measured, nor network drives, Windows and Linux.
