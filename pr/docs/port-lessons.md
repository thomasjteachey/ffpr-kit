# What ports got wrong, and what stops it now

Every fault found by playing a port beside its SNES game ([duet.md](duet.md)), kept for the next port. Read it before
starting one, and add to it whenever one is fixed.

**An entry says**: what the player sees, why it happened, what fixes it, and what finds it without playing. "Built in" means a
new port gets the fix by itself; "data" means the kit's tables hold it for every mod of that game; "each mod" means its own
port still has to do something. A fault that nothing finds without playing is work left over: see [the last section](#still-found-only-by-playing).

**When you fix one**: fix it in the kit if another mod could have it, add the check that would have found it, then write the
entry. Name no mod here.

## Characters

| The player sees | Why | Fix | Found by |
|---|---|---|---|
| A guest or a new member has the wrong level, stats, gear or experience | The remaster keeps its own records for them | Built in: the porter reads the ROM's records | `duet_run.py mechanics`, the duet's comparison after each stop |
| Someone knows spells the mod took away, or joins without their first ones | The remaster builds two characters' magic into its code, and gives list spells only at a level-up | Built in: natural magic follows the mod's list, also at joining | the duet (spells after a join) |
| Gear disappears with somebody who leaves | The SNES scenes undress them; the remaster's scenes don't | Built in: `port_unequip.py` puts it into those scenes | the duet (items after the stop) |
| Magic evade on the menu pages is too high | The character's own part was counted twice | Built in | `mechanics` |
| Optimize, or a scene that dresses somebody, puts on other gear | The remaster goes by attack and defense. A mod's menu can sort by a table of its own and leave other items out | Built in: `optimum_order.py` reads both, `OptimumOrder` follows them | `play` |
| Somebody comes back in the middle of a battle far below the SNES's level | The remaster's battle join asks for no level, so the mod's rule for who comes back never ran | Built in: `SnesRecruitLevels` asks the rule there too | the duet (a level more than five off after one fight) |
| Somebody joins with empty hands, though the SNES gives them gear | A scene takes the gear off everybody who *could* be in the party. On the SNES somebody who never joined has nothing yet and gets their gear at the meeting; the remaster had already filled their hands | Built in: `port_unequip.py` undresses such a character only once they have joined, and dresses them at a late first meeting | the duet (gear after a join) |
| Everybody's HP and MP grow along other numbers from one level to the next | The US and the Japanese game have different tables of growth, and the remaster follows the Japanese one | Built in: the porter writes the ROM's own curve when the mod's differs from the remaster's | `mechanics` (growth) |
| Somebody who joins late has far too much experience | The mod raises newcomers to the party's level, and the port added the difference on top of what the remaster had already raised | Each mod: set the experience, don't add it | the duet (experience after a join) |
| Gear the party wore at the start is in the bag as well | The bag of the remaster counts what is worn. A start that takes "what is in the bag" away, or compares it, takes or finds the worn pieces | Each mod: undress first (`Wardrobe.Dress(who, empty)`), then deal out | the duet, at the first stop |

## Battles

| The player sees | Why | Fix | Found by |
|---|---|---|---|
| An attack that can't miss on the SNES misses | The remaster's physical attacks always roll | Built in: the ROM's own mark decides | `mechanics` (hit rates), [rom-judge.md](rom-judge.md) |
| A scene's fight has the wrong monster of that name | Several monsters share a name, and the first was taken | Built in: matched by the SNES battle | the duet (who fights) |
| Gear for imps works wrongly | It went by item number, and mods move items | Built in: it goes by the item's own mark | `mechanics` |
| A skill that removes a target fails in some fights | The remaster refuses it in more fights than the SNES | Built in | the duet, in a fight ended that way |
| A boss stands still for a long time under poison, sap or regen | The remaster starts no turn while a tick's effect and its three-second line are on screen, and with several of them that never ends | Built in: a tick holds no turn (`TicksHoldNoTurn`) | the duet, in long boss fights |
| A boss says its last words again and again, and the fight never ends | The fight waits for lines still to be shown, and the count of them went on from fight to fight: one that had ended in the middle of a speech left it uneven until the game was closed | Built in: every fight counts its own, and the wait has an end | the duet, in a run of many fights without a restart |
| A boss with two acts in a turn does only the first, and its line never shows | The remaster lets the monsters take only so many acts in a row before the party has one (one for a lone boss) and throws the rest away without a word | Built in: monsters on their SNES scripts are free of it (`Ai/EnemyTurnLimit.cs`) | the duet (speech); "0 acts" after a turn the log planned with two |
| The game logs errors, and a monster stands half drawn, when a boss calls its partner back | The partner comes back in the very place of the one that fell, while the blow that felled it still plays: the rest of the blow looks for the one that is gone | Built in: the newcomer waits until that blow is over (`SnesAiHostEntries.cs`, `UnderBlow`) | the duet ("the port logs an error"), with an attacker strong enough to fell one of the two |
| A fight on a ride, or one a scene picks by chance, has monsters of another place | The SNES event names a battle group of its own there; the port followed the remaster's party of the same look, which another event shares | Each mod: the seed or the data says which group each *script* fights, not only which party stands for which | the duet (who fights); list every battle command of the events with its group |
| What bosses say is the remaster's | Their lines sit in the monsters' own scripts, which the line map left out | Data, and the porter reads them | the duet (speech) |
| Some bosses cast the unmodded game's spells, change their turns at its HP, or flee though the mod forbids it | A boss whose fight needs the remaster's own routine keeps the remaster's script, and with it every number of the unmodded game | Built in: the mod's spells, HP limits and timers go into a copy of that script, and a turn the mod took out leaves it (`ai_kept.py`); what has no place is in the port's log | the duet (a boss fled on one side only); list the monsters the port kept a script for and compare their two SNES scripts |

## Scenes

| The player sees | Why | Fix | Found by |
|---|---|---|---|
| A scene lacks a line, or has one the mod cut | The mod's dialogue has more or fewer turns than the remaster has boxes | Built in: `dialog_boxes.py` adds and hides boxes | the duet ("the port never says", "only the port says") |
| The party steps apart and comes together again for no reason | The mod cut a line together with the movement around it; the port hid the line and left the movement | Each mod: cut the staging with the line | the duet (who stands where during a scene) |
| Somebody of the old story stands in a scene where the mod shows another | The remaster's scripts move the story's character himself (a negative number in `SetPuppet`), whether or not he is in the party; the mod had changed the person on the map | Each mod: recast those steps with the map's own person or the leader | the duet (who stands where during a scene) |
| The fight or the reward comes at once, where the SNES game plays a scene without a word first | A mod often cuts only a scene's lines and leaves its people's steps. The port cut the whole scene | Each mod: `recast_story` runs the remaster's scene without its lines; a jump over a scene needs a look at the SNES script's steps | the duet ("walks the room's people about on one side only") |
| A boss who dives, flees or falls in a scene of his own pays no experience and no magic points | His battle script ends the fight itself (`BattleForceExit`), and the remaster pays only for monsters that die. Nobody noticed in the original, where these bosses are worth nothing; a mod that gives bosses experience does | Each mod: `pr_script.boss_falls` lets him die where his script ended the fight | the duet (experience) |
| A scene is missing for one kind of gift only | The mod cuts the scene when the gift is a thing and keeps it when it is a person; the port cut it for both | Each mod: ask what the gift is first, then play or pass the scene | the duet (who stands and walks in a scene) |
| The gift comes a room too late | The mod gives it right after the fight; the port hung it on the next scene of the original | Each mod: give it in the script that follows the fight, and keep the later place only for old saves | the duet (items, lines) |
| The port plays a long scene the mod passes by | The mod sets a "seen it already" flag at the start, so the original takes its short second way; the remaster's first way doesn't ask that flag | Each mod: send the scene down the remaster's own second way | the duet (lines one side never says, the time a scene takes) |
| A scene runs straight on where the SNES leaves the party free to walk | A port joined two SNES events into one script because both belonged to the same check | Each mod: let the first scene end as the SNES one does, and hang the second on its own steps | the duet ("the party ends in another room", then "the step sets nothing off") |
| A ride or a chase is longer than the mod's and has more fights | The mod shortened a table that isn't an event (the mine cart's list of turns and fights) | Each mod: the port's scripts for the left-out stretches are passed over | the duet (the battles differ in number) |
| A choice comes up without its question, or with the wrong options | The remaster asks it elsewhere | Built in | the duet |
| A mod's own event command is skipped with all that follows | The reader stops at a command it doesn't know | Built in: `event_layout.grow_commands` learns its length from its handler. What it *does* is each mod's | `event_diff.py` |
| A mod's own lines around a battle go missing | The remaster plays that battle's scene itself | Built in | the duet |
| A scene hands out the original's item, or nothing where the mod rewards the player | The remaster's scene gives its own; a mod's gift sits in a command or two of a scene that looks unchanged | The port's script gives the mod's (each mod) | `event_diff.py <rom> --effects --port <folder>`; the build's `port_misses` (stage "gifts") |
| An esper nobody can get, and the scene around it gone | Our own list said the mod gives nothing there and had the gift and its lines taken out. The mod still plays the scene | The list corrected. Built in: the build also names a gift the port took out while the mod's events still give it, espers too | the build's `port_misses` (stage "gifts"); a mod's test that no event shows a dialogue its list calls cut |
| A counter moves by the original's steps (how much a fish heals somebody, points at a dinner) | The remaster has these numbers in its scenes, now and then others than the SNES's | The numbers from the ROM, for every mod that changes them: `data/snes_native_counters.json` (`amounts`) lists the SNES commands beside the remaster's own | `event_diff.py --effects`, the `word_` lines: go through them one by one; a new one gets a row in that table |
| A person, door or lesson doesn't wait for what the mod makes it wait for | The mod's events ask for a story bit the original's don't, and the remaster's scene knows nothing of it | Each mod: `event_gaps.py <mod.sfc> --conditions` lists every such question with its place and the lines near by | the list, then a play |
| Somebody the SNES has isn't in the remaster at all (a couple behind the houses) | The remaster left them out, so the mod's words for them have nobody to say them | Each mod: put the person back as a new one in the room, with the SNES's own bits as flags | the duet: nobody at the spot |
| A notice of the remaster's ("Obtained X-Potion!...") where the mod has somebody speak | The line map pairs the two, but a notice has no speaker, so the line stayed the remaster's | Built in: the spoken turns come as boxes and the notice goes | `event_gaps.py --lines` |
| A present arrives without a word | The notice and somebody's answer were one dialogue: the answer got its box, the line for the notice was hidden as said | Built in: a gift no other notice of the scene tells takes the line that gives way (`dialog_place.boxes`) | the duet ("the port never says") |
| The room stays silent after a boss | The port sends the party to another room and back after the fight, and nothing starts the room's song again | Each mod: a script that brings the party back plays the room's song. Its number is in the map table, or in the map's own script where that is 0 | the duet ("another song plays at the end") |
| A line that only a certain member of the party says is missing | The SNES calls a small script of its own for that character; the reader of the order of lines didn't look there | Built in: the box is put in with "if they are in the party" | `event_gaps.py --lines` |
| A character who isn't there says something | The mod passes over the line when they aren't in the party: a second way to write the same condition, which the box ignored | Built in: `dialog_boxes.party_only` reads both | the duet ("only the port says") |
| A heading of the remaster's in the middle of the mod's words ("Learning Spells") | Short centred lines are kept as the remaster's (place names, signs), also where they head a part of a speech the mod rewrote without it | Built in: a heading the original's dialogue has and the mod's no longer does is hidden (`dialog_place.boxes`) | the duet ("only the port says") |
| Somebody says two lines that contradict each other ("I have no idea what you mean", then the offer) | The mod says one or the other, by a question its script asks first; the original said both in a row, and so does the remaster's scene | Built in: the question is asked before the first line too (`dialog_boxes.either_or`, `part`) | the duet ("only the port says") |
| A line, room or treasure is right in one place and not in its copy | The remaster splits one SNES room into several, by place or by time of the story | Data: every copy is paired (below) | the duet, `test_snes_maps.py` |

- **A fix in a scene isn't in the test.** Some ports ship their scripts as a recipe made by another step than the plugin's build. After a
  change to the scripts, make the recipe again before packing, or the old scene is tested.
- A question the mod adds starts with the cursor on its first choice, as every one of the SNES game's does. Ours of "ready?" started
  on "No", and whoever pressed straight on was sent back to the menu. The audit's lint finds one now ("cursor").

- **A check the mod took out.** The mod blanks a condition with nops, so a line is always said or a stair always there; the
  remaster's scene still asks. `port_native_bits` finds each one and takes the remaster's check out too. Where the check
  guarded no dialogue, the bit needs a row in `data/snes_native_bits.json` (`story_bits`); the port's log names those without one.
  A randomizer whose own tools run its scenes sets `scene_checks = False` in its profile.

## Dialogue that keeps the remaster's words

All of these looked the same in play: one vanilla sentence in the middle of a changed scene.

| Example | Why | Fix |
|---|---|---|
| About 240 story and battle lines | The line map had no pair for them, or a twin's | Data: `dialog_map_corrections.json`, "place". The dialogue check now lists the rest as "unsaid" |
| A joke in place of a line with none of its words | The line counted as another scene's | Built in: what the mod's event says at vanilla's own spot belongs there |
| "No" does yes | The mod asks No/Yes where vanilla asks Yes/No, and the scene's branches are vanilla's | Built in: the same answers go back to vanilla's order |
| Half a hint, or "Press ± to switch" | The remaster keeps a touch and a gamepad version of a hint, and they shared the text; the SNES font's button icons have no letter | Data: "touch" pairs. The dialogue check lists hints without a button as "icon"; the words are each mod's |
| "Got 'em! Over here!" | Taken for an item notice, because it starts with "Got" | Built in: a notice also names a thing |
| A dying man's last words | A pause before a new row was taken for sung text | Built in: only timed rows are |
| A soldier's shout in a scene the mod moved to another map | The number counted as "given to another scene" | Built in for the mod that had it: only when the words changed too |
| "Food! Chop chop!" | The mod's event shows another number's line at that spot; the old number is left over in the ROM | Built in: `rom_dialog.other_lines` reads both games' events. A mod with its own text step has to call it |
| "Hold it right there!", a gravestone, "Two years later..." | Short centered lines stayed the remaster's, taken for its own signs and names | Built in: `dialog_place.captions` gives one the mod's words when the mod changed them and the same command still says it |
| One person says the other's half | One box for a dialogue of two speakers | Built in: the box keeps its speaker's part, the other gets a box |
| The remaster asks a question of its own ("Send the letter for Lola?") right after the mod's | Its scenes put a question of their own before some choices, which no line of the SNES is | Built in: `dialog_boxes.questions` finds them, and the mod's last words before the choice go there | `event_gaps.py --lines`; the duet ("only the port says") |
| A notice speaks of "Rust-Rid" where the mod says "Bought lubricant!" | Item notices stay the remaster's, whose script names its item | Built in: a notice in words of the mod's own is shown (`dialog_place.captions`) | the duet ("the port never says") |
| One box holds a whole talk of two people, under one name | The remaster has one line for the dialogue, the mod made a talk of it: every turn went into that line | Built in: a box keeps one speaker's turns, the others get boxes with their own names (`dialog_place.one_voice`; 20 scenes) | `dialog_place` itself; the duet can't see it (the words are all there) |
| The mod's character has the remaster's name on his box, or nobody's name is on it | The SNES writes the speaker into the text ("LEEROY: ..."), the remaster shows him on a plate of its own file, which stayed the remaster's | Built in: `dialog_place.plates` gives the plate the mod's name (309 lines in one mod) | `dialog_lint` "speaker" |
| A scene ends with a sentence that belongs elsewhere, or says its last line twice | The remaster gives each speaker a line, the SNES has them in one dialogue: a short answer ("Where's she?", "What!?") found no pair or a weak guess, and its half of the dialogue became an extra box | Data: 35 lines placed. The dialogue check names the likeliest line for each "unsaid" dialogue. Built in: `dialog_lint.passed_over` finds a line beside a turn nobody says; its test keeps the shared map clean |
| "...", "Kupo!", "Fire!" stay the remaster's | Too short to be known by their words, so the line map had no pair | Data, found by place: `event_gaps.py --pairs` lists the people of both games who stand at one spot and whose lines have no pair | `event_gaps.py --lines` |
| A speaker says the sentence that comes after theirs | The mod made the scene a few bytes shorter, and the next line's command now stands where the old one's was | Built in: a dialogue the mod still says within 128 bytes was only moved | reading the lines of one scene |
| R.I.P. on a gravestone stays "Here lies" | A sign all in capitals was taken for a cipher's letters | Built in | `event_gaps.py --lines` |
| A friend's short line is a boss's taunt | "Everyone's here..." matched on its English alone, 1300 dialogues away. The same guess put story lines on battle messages | Built in: a match on the English alone counts only near the other lines of its event. Data: 9 lines |
| "...nice going. Idiot." in a scene that hasn't it | The line was placed by hand on a dialogue vanilla never shows, and the mod put a joke of another scene there | Data: placed again. A dialogue no event of vanilla shows is no place for a line |
| "Biff!" "...biff?" loses its echo | The same words twice running counted as a repeat | Built in |
| The remaster's second half of a line follows the mod's | The mod made one line of two, and the leftover was a loose match, so it was left alone | Built in: the rest of a dialogue whose text is gone is hidden | the duet ("only the port says") |

## Rooms

| The player sees | Why | Fix | Found by |
|---|---|---|---|
| Nothing yet: the mod's changes to a room never arrive | The SNES reuses one room for several places (train cars, an opera house's foyer and dressing room); the remaster has one each, and `snes_maps.py` leaves out look-alikes and rooms whose door sits a cell off, or takes one of four alike caves for another | Data: pair them by walking both games' doors in step, and take a pair where the party can walk on the same cells. Where only a scene leads (a lift down to a mine cart), by the lines said there | `snes_maps.py unpaired`, `test_snes_maps.py`, the duet ("the party ends in another room") |
| A hall of the mod keeps the original's people, chests and events | The remaster joined the halves of two SNES maps in one room, and only one of the two maps was paired with it | Data: both are paired (`snes_pr_maps_overrides.json` "maps") | `duet_run.py ... play` lists such places first, before a game starts ("no floor") |
| A treasure of the mod can't be had | The mod added or moved a chest to where the remaster has none | Each mod: the porter's log names them ("treasures of the mod the remaster has no chest for") | the porter's log |

## Steps of the build that change the game's own scripts

A new step that edits the remaster's scenes breaks three things that no single port shows:

- **Two parts of one mod ship the same script**, and the merge stops with a conflict. Give the step the other folders and change
  the script where it lives (`port_unequip.port(others=)`, `port_events.refight(folders)`).
- **A seed made without the ROM lacks the step's files**: the player's generator only has the game files its bundle lists. The
  step names what it reads (`game_files()`), and the bundle's list takes that in.
- **A room newly paired with a SNES map takes its events too**: two people may share one spot of the SNES map at different
  times (the Phantom Train's ghosts, one map for two cars). A scene that tells the other one's event stays theirs.
- **The audit calls new lines "without text"**, because a plugin's lines aren't in the game's message files. Every table of lines
  a plugin adds goes into the audit's `extra_keys`.

## A mod nobody has ported before

The mods with tools of their own hide what the porter does alone. When a changed mod's ROM went through `tools/port.py --rom` as if
it were new, three steps stopped it: a story bit without a flag file, a module only the mods have, a key the event rows don't
have. After that it still lacked what the mods' own tools called: the added and hidden message boxes, and the gear that goes back
to the bag. All of it is in the porter now (`port.scenes_as_the_mods`).

- **A fix belongs in the porter, not in one mod's build.** When a mod's own tool calls a new shared step, let the porter call it
  for a port from the ROM alone too, and run one: `python tools/port.py --rom <changed ROM> --name Fresh --ignore-moved`.
- **The script reader stopped at long scenes.** It looked 48 commands past a jump to the world map for the scene's end, and gave
  up on people whose talk ends aboard a ship: 4,000 commands and 150 lines of the unmodified game were read by no tool (the
  flight from Figaro, Cid's island, the ending). `snes_events.Program` reads them all now, and names the entries it can't read
  (`bad_entries`): in the unmodified game there are none, so one in a mod is a fault of the mod's ROM.
- **A line of a scene that is never run was added to a scene.** `dialog_boxes.heard` counted any bytes that look like a message
  command; it goes by the scenes that can be reached now.
- **A whole dialogue given to somebody else kept the remaster's line.** No line may show another speaker's words under its own
  name box, so nothing was placed and the old line stayed. `dialog_place.boxes` hides it now and adds the new speaker's boxes in
  its place (seven scenes in one mod).
- **A message the mod put into a scene was never said.** The remaster's scene has no line for it. `dialog_boxes.inserted` finds
  the messages that stand between two lines of the original's, and the place step gives each a box of its own there.
- **An answer does another one's thing.** Two mods list the airship's choices in another order and word them anew, so "Lift off"
  stood on the answer that flies to the Floating Continent. `dialog_place.as_asked` puts a mod's answers back into vanilla's
  order, whose branches the remaster's scene has; it knows reworded ones by their words now.
- **A line the mod took out was said beside the one it put there.** The new message got a box of its own, and the remaster's line
  for the old one stayed. `dialog_boxes.replaced` finds a message that stands between the same two as the one it replaces, and
  the remaster's line says it (`Placement.stand_ins`).
- **A tirade ended in the original's words.** Short centered lines are left alone, as signs and captions; the last word of a
  speech is centered too. `dialog_place.centered_speech` gives those the mod's page: somebody says them, and other lines of
  their scene say the same dialogue.
- **A question without its words.** The original shows two answers alone where the mod asks first ("Keep reading?" under a page
  of a diary). `dialog_boxes` puts the question's words in before the menu, where no line there says them.
- **A question with answers of its own shows Yes and No.** Some scenes ask with a window that can only say those two, whatever
  the texts beside the question are: a riddle ("Geshtal" or "Gestahl") could not be answered. `dialog_boxes.name_answers`
  makes such a menu list the mod's answers, and turns the branches round where the SNES lists No first.
- **A question kept the remaster's answers.** One scene of the remaster asks two questions of the SNES's in one group of
  answers, so none was placed; another took a neighbour's. Pair them in `dialog_map_corrections.json`. The dialogue check
  (`unsaid`) now names each reworded question whose answers were not placed, plain yes and no aside.
- **A riddle was half the mod's and half the original's.** The letters on four gravestones were left alone (a single letter is
  too little to pair by itself), and so were the answers, while the mod asks another riddle there. A line paired by hand takes
  any text now, and the 33 lines of that riddle are paired. When a mod changes a puzzle, look at every line of it.
- **"The rescue is done" was true from the landing on.** The hand-made tie of SNES bit 090 went to the remaster's flag of an
  earlier scene, so a changed event in that town took its later way at once. The two games' flags side by side after each stop
  showed it (`snes_event_overrides.json`).
- **A ROM opened by hand lost what stands after a question.** `snes_events.Rom` left its table of questions empty unless the
  caller filled it, so a scene's later commands were not found (the gear of the four Gestahl keeps never came back). It reads
  the table itself now.
- **A room the remaster keeps twice needs a changed scene in both copies** (a train's car before and after a scene). The step that
  binds changed events took a second fitting room for doubt and bound neither, so naming more of the rooms' pairs lost events. It
  binds every copy now, and removes and adds people in each (`event_autobind.confident`, `rooms_for`).
- The plugin of such a port calls `StoryBoxes.Apply` and `Load`, and `FieldEquip.Enable`.

After the first port that runs, go through the three lists of `tools/event_gaps.py` (`--lines`, `--conditions`, `--pairs`): what the
mod's events say that the port says nowhere, what they wait for that the original's don't, and the people whose lines are paired
with nobody's.

## Not faults: where the remaster differs on purpose

Look here before "fixing" one of these.

- A scene may start a cell earlier or later, or with the action key where the SNES waits for a step.
- Two hidden treasures side by side may be one pick-up, in the room before (`port_chests.MERGED`).
- A hidden treasure of the SNES sparkles in the remaster, and lies a cell lower where the wall was redrawn (`port=` in a route).
- Shopkeepers greet and say goodbye; a SNES shop may open without a word (`ff6_ids.ACCEPTED`, for every mod of that game).
- A fight can be a scene without a battle, and a place can be silent that has music on the SNES.
- Who joins by chance, and which of several fights is drawn, differs from run to run in both games.

- A flag may count what the SNES only notes (how often somebody was refused), so one is set where the other isn't.
- A treasure of money says "Obtained", one of an item "Received"; lines a mod left alone keep the remaster's own translation.

## Mistakes in the testing itself

- **Somebody who comes at the last moment never came**: the player went on to the next stop as soon as the field was free, and he
  comes when the escape's clock has nearly run down. A stop whose scene leads elsewhere waits for it now (`to=`). It also answered
  questions in the frame they were asked: that scene takes its timer off, asks and sets it again, and the game drops a timer a
  frame late, the new one with it. The player now takes ten frames to answer. `timers` shows what runs.
- **Nobody waited on the island**: a scene still going on when the wait began counted as what the stop waited for. Time to let
  pass (`idle=`) now starts once the scene is over.
- **A guardian that only one command ends was hit until the clock ran out**: the player used that command only on a monster whose
  full HP is above 1, and the fight had been shortened by giving it 1 of 1. It now goes by the last point alone.
- **A hook that is installed and never runs**: the game's class has a helper of the same name for managed arrays beside its own
  method, and the first was hooked. `Patch` by name now takes the game's own. A new hook is proven by a line of its own in the log.
- **"The spear is missing"**: somebody who only lent a hand earlier has a row with gear, which no bag ever held. Who hasn't
  joined yet isn't counted (`ff6_ids.strangers`).
- **A flag "differs" for good**: the table tied the SNES bit to another flag of the same scene (a song sung wrong), found by
  votes. Ties confirmed by hand go in `snes_event_overrides.json`, which the comparison reads too, and a tie that held in half of
  its scenes or fewer no longer counts beside a better one.
- **"Nothing answers the action key"** at a crate: the SNES event asks which way the party looks, the remaster has a plain step
  there. `ff6_ids.faced` finds these.
- **The wrong person**: an idle figure stood nearer than the one who talks. Those who answer something go first.
- **"The boss never says it"**: a monster draws its taunts by lot, in both games.
- **One scene for the port, five stops for the SNES** (the opera's dance): `with` on the later stops plays them as one.

- **A boss never falls** in the SNES half: it heals more than the party's hits take. The tool now wears it down further with time.
  The port's half does the same (`fights wear on`): the ghost train took four minutes to chip down before.
- **"Another song plays"** where both are silent: SNES song 0 is silence, not a song.
- **What ordinary people say was never compared**: a person without a script shows the line their entity names, which no script
  hook sees. The story player logs it as `[person message]`.
- **A flag "differs" that both games used rightly**: the SNES uses bits 170 to 19F for one scene after another, where the
  remaster has a flag for each. `ff6_ids.reused` leaves them out; a table that ties such a bit to one flag is right in one place only.
- **Nothing begins** at a `wait`: the remaster ended the scene with the talk before it. The stop counts as done where it leads.
- **The wrong one of several who walk about** (soldiers to talk to at a banquet): the nearest was taken. The stop now names the
  script that sets the remaster's flag for the SNES one's story bit (`ff6_ids.doers`, `by=`).
- **A room can't be left** where the SNES exit is a wide strip: walls close most of it, and the remaster has its trigger on the
  one open cell. `ff6_ids.edge` takes that one.
- **A battle only one game has**, with nobody in it who has a name: a scene drawn as a battle. Such battles aren't compared.
- **The port goes another way after a question**: the remaster's cursor starts on the second choice in a third of its questions,
  the SNES one always on the first. The port is given what the SNES party picked.
- **Extra gear in the bag** while there are several parties: the ones that wait wear theirs too.
- **A timed question** (the opera's) goes on without a press: its answer still counts as given.
- **"No way" in a corridor**: somebody stands in it. `loose` on the stop talks past them. `explore` looks again for two seconds,
  because people walk about.
- **A run's saves are gone**: a reinstall after the last case wiped them. The runner no longer reinstalls with nothing left to run.
- **A tool reports faults that are long fixed**: it read an older copy of the kit's tables. A tool outside the porter sets
  `prdata.KIT_FIRST = True` before it loads the others.
- **Matching lines by their English** finds little, since both games were translated anew. The Japanese of both is nearly the
  same: compare that (`build/dialog/jp_turns.json` against the remaster's Japanese lines).
- **The run ends in the middle of a battle on the map**: a patrol walked into the party on the way to the boss, and its fight
  counted as the stop's. `loose` goes on until whoever the stop is for is gone.
- **"A boss is missing"** where monsters come in waves: only the first line-up was read. The battle's own row has all of them.
- **"The step does something on the SNES"**: somebody was poisoned, and lost health with it.
- **A room whose floor comes and goes** (pit fields under switches): no way through it at any one moment. `over` on the stop
  plans across the moments, with each switch's effect on the floor.
- **A door that leads nowhere**: it stands on a sideways stair, no side of its cell is open, and the tool took the party to
  another floor of the room to find an open one. A cell with a door on the party's own floor needs no other floor.
- **One stop ends the run**: the party was left in the wrong room, and the next stops found nobody. Each stop now names the
  room it begins in, and the party is taken there ("taken to" in the record).
- **"Nobody near"**: who is a person on the SNES can be a thing here (a magicite, a sign) that answers with a script.
- **The wrong one of three stones**: the scene had moved them a cell on the SNES. A person less than two cells from the place
  the room gives them is looked for at that place.
- **A boss "calls nobody" and says less**: the quick test fight was over before the call. The battle's second byte says who is
  there from the start; the others may be missing on either side.
- **The espers are missing from the bag**: the remaster keeps them in a list of their own.
- **The opera is lost**: it is a scene of the game's own code with a choice window of its own, and a timed button in the dance.
  `answer` reaches both now (`HarnessOpera`), and its lines are in the log like any others.
- **Cid doesn't die**: on the SNES he is dead once his health is under 30 and the party comes back into the room. The remaster
  wants him spoken to once more, lying in bed, and the party out and in again.
- **Somebody far below the SNES's level after a scene**: a mod raises a character by an event command of its own, and the
  remaster has no join at that place for the plugin to hang it on (somebody who never left the party). List the mod's level
  commands (`snes_events.py`: 77, or what the mod made of a free command) and give each scene without a join a
  `SysCall "KIT:level_least <character> <level>"`. The comparison calls no jump of more than two levels chance.
- **The same fault on ten later stops**: money, items and levels carry on. Fix the first stop and compare again before reading on.
- **The question gets the other answer**: the remaster lists some choices the other way round ("Leave her" before "Take her").
  The port is told which message the answer is, not its place in the list, and the two lists are compared.
- **A ladder or a belt "does nothing"** when stepped on: the SNES starts it with the step, the remaster with the action key. Where
  the remaster has such a thing on the cell, the stop becomes a press of the key.
- **The stop ends on the belt**: the field is the player's while a belt, a crane or a lift moves the party. A stop begins and ends
  only when nothing carries the party.
- **A turtle to ride isn't there**: it only passes by. The action key is tried for a while.
- **A fight that never ends** can be one the party has to lose. `lose` on the stop leaves the first fight to the monsters.
- **A monster's line is missing**, but the port has it: it answers one kind of attack, which the quick fight never made. It is told,
  not counted.
- **"Other answers to choose from"** for a plain yes or no: the remaster's own Yes/No window has no texts of its own to read.
- **A text list reads empty in the game**: LINQ over one of the game's string arrays gives nothing. Go through it by index.
- **The airship turns instead of flying**: in the view from behind, a direction key turns the ship. With L and R held it moves
  sideways, and the way it faces is measured from where a press took it. At several times the speed the shortest press goes past
  a cell, so the clock is slowed for the last ones, and the ship sets down on the nearest cell that lets it.
- **The deck is never reached**: which key leads there is a setting of the game's field (`keyTransitionInboard`), so ask it.
  Cancel lands the ship.
- **A flag differs, and nothing else does**: two SNES bits were tied to one of the remaster's flags by one event each. The scene
  that sets the flag tells which is right; the tie goes in `snes_event_overrides.json`.
- **A boss that plain blows can't end** (it dodges them all, or comes back twice): `does=` with a spell.
- **The original game goes black**: a mod's own script can be broken where it was never tried. Three guards in one room point
  two bytes before their script, and the first touch stops the SNES. `tame` keeps out of it; the port does what was meant.
- **The last stop "never ends"**: the ending runs for over half an hour. `secs=5000`. It is done when the game offers its
  "Completed Game Save"; the player used to answer that window "No" for ever.
- **A fight stands still after a scene in it**: the game lets nobody act while its message window is open. A scene had opened an
  empty one for its next line, and the test player skips lines. It plays them out now when a window is open already. The
  report of a stuck fight names what an attack is still loading; if it names nothing, look at the window.
- **The same fight again and again**: a trap that throws the party back never leaves it on its cell. A stop on a cell is done once
  a scene began while the leader stood there.
- **A dream, a visitor, a find that only one side has**: look for a random jump in the SNES's script and `SetRandomValue` in the
  remaster's. With one in both it is luck: accept it, with the reason.
- **"The step does something on the SNES"** where it only sets a bit the remaster has no flag for.
- **"No vehicle on this map"** beside an airship one can see: a ship a scene has parked is a picture until its next scene begins,
  with an event beneath it that answers the action key. `ride` goes to that event.

- **"A battle ended Held"**: a monster that walks about caught the party after the stop was done, and the next stop began in the
  middle of that fight. Only a note now.
- **"2 differences", and half the route not played**: the report joins a run with the ones before it, so a run that stopped early
  still looked whole. It says now how many stops weren't played, and from where.
- **A bet that is never placed**: the player presses the action key every few frames while a scene runs, also in the middle of the
  steps that work the Coliseum's menu, so its question came and went. It keeps its hands off while that window is open.
- **The way out isn't taken**, now and then: the remaster asks "Leave?" there, and the direction still held from the last step moved
  the cursor to "No". The player answers that question itself now.

## Still found only by playing

Each of these should become a check:

- A scene of the mod's that the remaster runs in another order.
- A room copy that is paired already, but with another SNES room as well as the one it is missing for (the train's compartments).
- A place where the mod walks, waits or plays music otherwise than the remaster's scene.
- **The wrong person again**: a dragon at large was met nineteen cells from where the room has it, and a stroller answered in the
  place of another one. Strollers are looked for at home now, and anybody met far from home there as a second try (`home=`),
  for a while: a dragon at large isn't always near.
- **Everybody a zombie at once**: a boss's curse counts down on the whole party, and the battle is lost the moment it ends, full HP
  or not. `keepalive fit` cures the curse itself now. A run also stops at the Game Over window at once: the game still calls that a
  battle, and the run used to wait there for half an hour.
- **The turtle doesn't answer**, one time in three: what swims up to the bank may be away just then. The player tries every side
  again for a while, as somebody would.
- **A ride "goes nowhere"**: the turtle's spot stands on the cell of another exit, and the player took that exit's door instead. A
  door on another SNES exit's own cell isn't this exit's (`ff6_ids.door`).
- **No second party to switch to**: the key that was tried opened the map. The player asks the field for its own key first, and
  leaves a map it opened by mistake.
- **Followed a doorway instead of the person**: several things of a remaster room have no number of their own (0). The player
  keeps hold of the very one it found.
- **A battle the story wants lost never ends**: the test player keeps its party alive, and some scenes only go on once it has
  fallen. The tape says which battles were lost on the SNES, and the port's side loses those too (`fights lose`).
- **Walked into somebody again and again**: on a narrow bridge the people of the room stood in the player's way, and one threw the
  party down. A stop marked `tame` sends those who stroll aside first.
- **"Ends in another room" after a change of parties**: the game learns which room a party stays in when it saves, at every change of
  room, and a test run skips those saves. It then took both parties to be in one room and loaded nothing. The step notes the room
  as a save does, and waits for the other room. (Players were never affected: their game does save.)
- **Sideways stairs "can't be climbed"**: the remaster moves the party up a cell as it walks left or right there. The player knows
  stairs by their cells now, and starts each try on the floor before them.
- **A floor switch stays up**: a fall had carried the party across it, which left the game a "stepped off" to answer, and the test
  player jumps to the cell beside the switch. It steps on again when the switch doesn't count as pressed.
- **A statue doesn't fight**: on the SNES the step before it starts the scene, in the remaster the action key at the statue does.
  The player presses the key when the same scene hangs on both.
- **A shared file that only builds for one game**: three spots of the test player asked for things only FF VI has, and nobody
  noticed, since only FF VI was built. Before a change to `plugin/PrKit` goes out, build a plugin for each of the six games.
