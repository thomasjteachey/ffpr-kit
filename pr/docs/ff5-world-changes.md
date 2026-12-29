# FF V world changes

The six little-endian offsets at C0/6ABD bound 319 six-byte records for five maps. Each record gives a row, column, width, bit offset and tile pointer. Add 0x1D0 to the bit offset. A bit can change several rows, and later records can replace earlier tiles.

## Comparison with the remaster

For each bit, the table lists every remaster story layer with objects on the changed cells. The comparison uses the inline entity lists in the world package as well as entity_default.json. The default objects are omitted below. A dash means no overlapping story object. An overlap alone does not establish that a story flag can safely be shared. A flag can also play a scene, remove a vehicle or change another room.

| SNES map | PR map | Bit | Rows | Overlapping layers |
|---|---|---:|---:|---|
| 0 | 10010 | 475 | 3 | ev_seal_stone3 |
| 0 | 10010 | 476 | 3 | — |
| 0 | 10010 | 477 | 3 | ev_seal_stone1 |
| 0 | 10010 | 478 | 3 | ev_seal_stone2 |
| 0 | 10010 | 480 | 3 | — |
| 0 | 10010 | 481 | 5 | — |
| 0 | 10010 | 482 | 4 | ev_e_0038, ev_meteo_wals |
| 0 | 10010 | 483 | 14 | — |
| 0 | 10010 | 484 | 2 | ev_e_0048, ev_e_0048_after |
| 0 | 10010 | 485 | 1 | ev_catapult |
| 0 | 10010 | 486 | 15 | ev_e_0067, ev_e_0075, ev_Ronka |
| 0 | 10010 | 487 | 4 | ev_e_0075, ev_Ronka |
| 0 | 10010 | 495 | 1 | ev_e_0084 |
| 1 | 10020 | 488 | 13 | ev_e_0105 |
| 1 | 10020 | 489 | 6 | ev_e_0372 |
| 1 | 10020 | 490 | 2 | ev_e_0115 |
| 1 | 10020 | 491 | 6 | ev_e_0372 |
| 1 | 10020 | 492 | 18 | ev_e_fire |
| 1 | 10020 | 493 | 8 | ev_e_0093 |
| 2 | 10040 | 496 | 1 | ev_e_bridge |
| 2 | 10040 | 498 | 4 | ev_e_0145, ev_e_0146 |
| 2 | 10040 | 499 | 14 | ev_e_0137 |
| 2 | 10040 | 501 | 18 | ev_e_0153, ev_hole_0000 |
| 2 | 10040 | 502 | 12 | ev_hole_0001 |
| 2 | 10040 | 503 | 57 | ev_e_alibrary_mountain, ev_hole_0002 |
| 3 | 10030 | 490 | 1 | — |
| 4 | 10050 | 498 | 3 | — |
| 4 | 10050 | 499 | 7 | — |
| 4 | 10050 | 501 | 17 | — |
| 4 | 10050 | 502 | 13 | — |
| 4 | 10050 | 503 | 58 | — |

## Xezat's Fleet

Events 251 and 264 in the original game set 489 and 491 respectively. Both changes cover the same strip of sea. The remaster's sc_map_10020 loads ev_e_0372 when ScenarioFlag1 104 is set and 115 is clear. The two native flag rows let the map choose that layout. Its 16 Hiryuu landing objects all answer the seed's trigger at (178,163). There is no trigger for flying over the ships. Other vehicle landings worth checking in play are the Catapult (485) and the merged world's tower (498).

## The Void and the sunken Tower of Walse

On the merged world, scenario flags 133 and 137 expose the hole over Tycoon after SNES bit 501. A return visit (bit 382) enables the flight into the Void and selects the deck at the Rift. In the remaster the same deck also serves other flights. Leaving it at the Rift leads to SNES map 476. At the underwater dock the shared exit for the timed dive leads to the sunken tower, PR map 485. The World 1 copy has no timer or route down to Gogo.

The Rift asks for one, two, three and four tablets on SNES maps 476, 479, 492 and 496. The check runs one tile before the door. The first event counts tablets and the second uses the result immediately. When it walks the party forward, the router takes the adjacent door. When it walks them back, they remain in the room. The entrance sound on the next tile must not consume the step.

Seed 12345 was tested with separate copies of saves from World 2, the Moogle Forest, the merged world and Fork Tower. The first three checks rejected parties with zero, one and two tablets respectively and opened with three. The castle refused the party with three.
