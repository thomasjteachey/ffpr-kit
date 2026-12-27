"""Offline audits of a port: what a player would meet, found from the port's files, the mod's ROM and the SNES game
itself, with no game started. pr/docs/port-audit.md is the guide.

  gate       a mod's audit as one command: its ports made once and kept, every audit on every port, a verdict
             against the mod's baseline of known findings
  model      a port for the audits: its files laid over the game's (and over a randomizer's static part)
  checks     a mod's own offline tools and tests as audits (a failing test, a log line, a tool's report)
  lint       any port: a script, room object or line a file names that nothing holds
  columns    a fixed port: a data row that kept its template's value where the mod's ROM record says otherwise
  ff6        FF VI for the column audit: a ROM's records by PR row, a port made for its audit
  prscript   what a PR script can do under given story flags (the walk the next three use)
  events     an event-VM port's SNES events: what each can do, what a player can start
  native     an event-VM port: the remaster's own scenes, rewards and triggers that still run beside the mod's
  rooms      an event-VM port: the SNES maps and warps that have no room or arrive elsewhere, doors that lead elsewhere
  rewards    an event-VM port: each reward slot given once, by something a player can do
  snes_ff5   FF V in the emulator: one event run from a scratch start, what it changed and the state it leaves; FF V's
             facts for the two below
  compare    an event-VM port against the SNES game: every event a player can start, run on both, the differences
  left       what an event leaves behind it on both sides: party, vehicles, timer, who is hidden, a dark picture
  lasting    such a state that only a later event takes back: the ways a player gets out with it still on

A mod's audit tool (tools/<mod>_audit.py in its repository) is a gate.Profile and one line: gate.main(PROFILE).
"""
