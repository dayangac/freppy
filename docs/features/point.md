# Point and ask

Click a part, a pad or a track on the board, or draw a box around several parts, and then write "what is this for?" or "move this to the edge". You need no names.

- **Click**: a pad or the space between the pads of a part chooses the part. A second click on the same part chooses the net of that pin. A track chooses its net.
- **Box**: the button "Box", or shift and drag. By keyboard: `B`, the arrows move the box, with shift they size it, Enter chooses. A part counts if its middle is in the box and its layer is shown.
- **Escape** clears the choice. Dragging and zooming are as before.

The choice stands in the text box, such as "R3", "net SDA" or "4 parts in the box", and goes with every message until you remove it. Under a sent message it stays as a link to the place. What the assistant shows on the board never changes your choice.

## What the chat gets

Facts from the design, not a picture: reference, value, footprint, pins with their nets and what else is on them, findings of the last check, the nearest parts and the distance to the edge. For more than three parts it is a short list, with the nets between them and the nets that leave them.

- "this", "it" and "these" mean what is chosen. A name in the message goes first.
- An action that needs a part or net and got none takes the chosen one. If several are chosen and the action takes one, none is picked.
- An action about something else than the chosen parts, without a name in the message, is held back once, so that it is asked again on purpose.
- The board on the screen becomes the one that the chat works on. If you look at a layout that is not the best one, the chat is told that its actions work on the best one.

## Limits

- The box is drawn in the tab Board. The tab FRep takes clicks, but does not show a box choice.
- At most 500 parts go with one message.
- While a check or a build runs, you can point at another board and ask about it, but the board that is worked on stays the active one.
