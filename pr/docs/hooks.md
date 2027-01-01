# Game hooks for mod plugins

See the [hook TODO](hooks-todo.md) for the ranked backlog.

`PrKit.Hooks.Patch` installs a Harmony prefix, postfix, transpiler, or finalizer on a game method. It checks for native methods whose machine code is too short or shared with other methods, logs failures, and returns whether the patch was installed. An overload can select a method by parameter types and set Harmony priority.

`PrKit.HookGroup` registers related patches under one name and reports how many succeeded. A mod supplies its own callback class; the kit does not decide what those callbacks do. Required hooks make `HookReport.Success` false if missing. Mark a hook `optional: true` when a game or version may lack it. A game type can be named as a string for plugins that target multiple Pixel Remasters.

```csharp
var hooks = new PrKit.HookGroup(harmony, typeof(MyCallbacks), "my feature");
hooks.Add(typeof(GameType), "Method", postfix: nameof(MyCallbacks.Method_Postfix));
hooks.Add("Other.Game.OptionalType", "Method", prefix: nameof(MyCallbacks.Optional_Prefix),
          optional: true, priority: HarmonyLib.Priority.Low);
var report = hooks.Apply();
if (!report.Success) { /* disable or degrade this feature */ }
```

`Apply` installs each registered patch at most once per group instance. Patch failures leave the game's own method in place. Callback code must still check the instance type where native method folding is possible, catch its own exceptions, and leave a safe game result. `Hooks.IsA<T>`, `Hooks.WarnOnce`, and `Hooks.NoteOnce` support that pattern.

For FF6, `PrKit.Ff6.SnesEsperEquip` owns the common `SetMagicStone` patch, finds the owned character, and evaluates mod supplied policies. A policy supplies `On`, `CanEquip`, and optionally `Rejected`. This handles equip restrictions, including seed dependent ones, without placing a mod's rules or data in the kit.

### FF6 battle and recruitment policies

- `SnesEsperBonus` maps seed bonus codes to the game's Esper bonus lookups. Supply the seed and original tables as delegates. Four espers have another bonus in the remaster than on the SNES (Quetzalli, Alexander, Odin, Raiden): with a seed they have the SNES's unless the seed changes it. Call `Patch(harmony, extendedLevels: false)` to use only the standard bonus lookups.
- `SnesRages` can disable Leap and teach Rages or observed Lores after a victory. Set the policy delegates and either feed it battle events or let it observe the game's victory hook. `StartSkills.TeachPending()` delivers queued abilities when someone gains the matching command.
- `SnesSteal` supplies the calculator's original outcome and the target's loot slots. Return a `StealOutcome` to override the hit and slot, or return null to keep the original. The optional observer sees both engine and overridden successes.
- `SnesRecruitLevels` supplies the recruit, first-join flag, party average, and the engine's expected target. Return null for the engine's correction, zero to keep the current level, or a higher target to use the engine's EXP and growth calculation. `Raise` is also available for applying a level floor to a saved character.
- `SnesCharacterJoin` calls a mod's callback after `JoinCharacter` finishes and the owned character exists. Use it for post-join ability, name, or save-flag reconciliation; without a callback, the game is unchanged.
- `SnesBattleRewards` puts a reward policy on FF6's result builder through the shared `BattleResultHooks` (see Battle rewards below). A policy that enables `SeparateMagicPoints` can provide different values for Morph, Esper learning, and the result screen.
- `SnesCommandWeapons.Apply` follows a seed and restores the original Runic and Bushido lists when it is cleared. A fixed table can call `Replace` with its expected contents to leave unfamiliar lists alone.
- `StealRecord` reads and writes the game's own record of what has been stolen from an enemy (FF V and VI count it per enemy; FF IV's is read-only), so a steal a mod makes itself and the game's Steal see each other. Don't ask `StealCountMaxByMonster(int, int)`: it bumps an existing count.
- `SnesVeldtReturn` observes the script local after the game chooses the Veldt return mode. A pre-join callback can return an interpreter result to handle the rejoin or null to let the game run it.

### Battle rewards and a port's own battle rules

- `BattleResultHooks.Apply<TResult, TStatus>(harmony, mod)` takes a game's result builder and one `BattleRewardMod`. It can adjust the collected EXP and wallet gil, alter EXP and ability points before distribution, and inspect the actual result after it. The game objects' original values are restored when the calculation exits. `PrKit.Ff5.BattleRewards` and `PrKit.Ff6.SnesBattleRewards` name each game's classes.
- `PortRule` starts a rule an installed port names in its `combat.json`: one plugin a process, and nothing is hooked when no port names it. `PortRewards` (`"rewards"`: EXP and ability points so many times over, up to a cap; harness `rewards`), `PortEncounters` (`"encounters": "every_step"`), `PortStart` (`"battle_speed"`, a new game's setting) and FF V's `OneEachJobs` (`"jobs": "one_each"`: the menu stays open while two of four fighters share a job; harness `jobrule`) read theirs with `CombatRules.PortSetting`. FF V's `Ff5/FormRewards` (`"next_forms"`: monster -> the form that takes its place) keeps the remaster from paying EXP and a drop for a boss's form that gave way: the SNES pays only the one that falls. FF V's `Ff5/WeaponRules` (`"weapon_rules"`; harness `weaponrules`) takes away what the remaster does for a few weapons by their item number, where the mod's are otherwise, and sets the escapes the Chicken Knife and the Brave Blade count. A porter writes them from `SnesPort.combat_settings`.
- Rules of the same kind for a mod whose battles follow its story (each file's comment has its `combat.json` part and harness command): `SwitchRows` (`"switch_rows"`: table rows and texts by event switches, set through `LiveData`, never inside a battle), `CommandLists` (`"command_lists"`: everyone's commands as their row says, whatever the save holds), `BattleTally` (`"battle_tally"`: a saved number that wins and escapes move, and weapons as strong as it), `AnyGear` (`"any_gear"`: who may wear and use what his job forbids), `WideNumbers` (`"wide_numbers"`: numbers with more digits than the game's fields).
- `LostFights` (`"lost_fights": true`) is for fights a story goes on from though they are lost (battle flag `LoseEvent`). With that flag the game lets no monster fall at 0 HP and ends every fight without a result. The rule hooks `BattlePlugManager.IsMatchBattleFlagTypes`, so that the flag counts only once the whole party is down: a win stays a win. `LostFights.Lost` tells the event host.
- FF IV's battle as the SNES counts it is `PrKit/Ff4/SnesBattle.cs` and the `Snes*.cs` beside it, one part of `"ff4_battle"` each (blows, spells and items by their records, spells where the game counts them otherwise, monsters, weapon casts, commands' riders and prices, stealing, rewards, monsters that come and go, the monsters' two rows, fights that play themselves); `tools/ff4_battle*.py` write the data from the ROM. Harness: `ff4battle`, `ff4calc`, `ff4force`, `ff4forms`, `ff4rows`.
- `KIT:shop` (`FieldShops`) opens a shop from a script and lasts until the field is back. The remaster's shop leaves the field in its Event state for its own script runner to end; the event host plays without that runner, so `SnesEventPrHost.Pump` ends the state itself (`FieldMaps.EndEventState`) after a script that began under the player's control. Skipping it locks the party in place.
- `Events/WorldReturn` gives the remaster's Teleport its way back in a port whose event package has `world_arrivals` (`snes_event_common.world_arrivals`): it keeps the world map and spot the party last left, in the save, and an event's warp counts only when its command says so (the dialect's `parent` argument). Without it a world the remaster gave no return points hangs in the spell's scene. With nowhere to land the spell is refused and costs nothing. Harness: `worldreturn`.

### Seeds with their own saves

- `SeedLibrary.SavesPerSeed` gives each seed its own save list. A mod that takes seeds in itself, so that one can be waiting for a restart, sets `Playing` to the seed the running game has: the list follows that one. `UnrecordedSaves` says which seed the saves from before the lists belong to.
- `OptionRules` lets one mod decide another's settings, for any game: a randomizer's seed says which gameplay settings of an options mod are the player's and which are held, so that everyone on a seed plays the same game. The randomizer calls `Give(settings, help)` when a run starts and `Give(null)` when it ends; the options mod calls `Follow(gameplay)` at load, `Poll()` once a frame and reads `Held(key)`. The names and the text the two share are only in that file. `Followed` is 0 while no options mod that follows rules is installed.
- `BoosterLock.Patch(harmony, when)` with `BoosterLock.Update()` once a frame holds the game's own boosters (EXP, gil, ability point, magic and stat multipliers, random battles off) at the plain game while `when` holds: the Config menu has no Boost entry, the field's random battle button does nothing, and a save made with boosters is put back. Harness: `boosters`.

### Seed runs: timer, LiveSplit, tracker, race, summary, soft reset, practice

`PrKit/Seeds` has what a runner wants from a seed mod; the mod says what counts, when the run is over and what practice mode offers.

- `RunTimer` keeps one load-free clock per seed in the seed's folder. Set its fields once (`Kinds` and `Done`: what counts and what is done right now; `SplitChoices`, `EndName`), then `Init(config)` and `Update(onTitle)` every frame. Tell it a New Game with `LeftTitle`, or give it `TitleMenuEntry.Chosen` and call `WatchTitle`. Call `Finish(end, at)` when the game is over: `end` for a mod with several endings (`EndNames`), `at` when the last fight was won earlier than now. `Done` returns null while the game can't say yet; a new game's first answer is what the seed starts with.
- `RunRace` and `RunFile` compare a run with a friend's finished run of the same seed: your n-th split with their n-th, finish with finish. A run file (`.run.json`) holds the seed, options, hash and times, and no names or rewards. It comes from another player, so `RunFile.Read` checks its size, shape, counts, lengths and numbers before anything is used, and `Refuse` says why a run can't be raced.
- `RunTracker` writes `tracker.json` and serves it on this computer with an overlay page; the mod adds its part in `Fill`. Leave out what the player can't know yet, such as an untaken check's reward.
- `SoftReset` (it ends the game's script and battle it cuts short, or the next New Game's opening would wait for them; `AtTitle`: end what the mod itself still had running), `RunPractice` (warps and fights that wait for the field) and `RunPages` (the Track pages; `RaceSeedRows` for the seed of the day and week). `SeedScreen.Timer` draws the clock and the gap in the corner.
- `RunClock`, `RunRace`, `LiveSplitClient` and `TrackerServer` don't need the game: `PrKit.Tests/RunChecks.cs` runs them. `RunHarness` registers `seedrun`, which drives all of it in a test run without touching the player's settings or files.
- `SnesEventRunner.EventBegan` names each event a hosted port begins or calls, for a mod that has to know an ending when it starts.

### Event and battle time hooks

- `EventSystemCalls.RegisterNamespace` dispatches custom script calls such as `MYMOD:command`, passing the command suffix to the handler. Return the interpreter's result, including its wait code. `RegisterExact` also supports native instructions. Return null to observe the call and let the game run it.
- `ChestBattles` owns the unopened-chest check and delayed battle start. A mod can customize other unopened chests with `OtherChest`, report its own pending events with `ExtraBusy`, and consult `Starting` to exclude direct chest battles from event remaps.
- `EventFlashes` takes an optional opacity instead of the script value for one flash. The original operand is restored after the instruction runs.
- `EventOperands.RegisterItemGrant` gives FF6 policies the incoming content ID and quantity at `GetItem`. Return null to abstain or a content ID to choose what the instruction grants. The highest-priority choice wins, with equal priorities resolved in registration order. The game keeps its quantity and interpreter result. A finalizer restores the content ID in the captured operand array on normal and exceptional exits.
- `BattleTimeHooks` uses the caller's predicate to hold gauge gain, chants, status timers, and optionally escape charge. Conditions publish the held frame for other plugins that keep their own clock. Pass `sharedProgress: true` for the other ATB games.

### Active field and battle observers

- `FieldMaps.Active` reports the active map ID and field revision through the cached field finder. It returns null during initialization, map changes, and departure. The revision advances after a map load even when the engine reuses the field object or reloads the same map. Consumers choose when to sample it and own entity settle times, script readiness, and save or roster readiness.
- `FieldCellEntry.Observe` reports FF6 player movement from one XY cell to another after native foot checks. It pairs the native movement start with `FieldController.OnPlayerMoveFinished` and the corresponding foot-monitor completion. The callback receives the map revision, both cells, and the native continuation flag. Movement must originate on the active field in player control with an idle interpreter. Loads, warps and scripted puppet placement bypass this pairing. The continuation flag can be false with an idle interpreter, so check field and interpreter readiness before starting an event. Observers run in registration order.
- `BattleActionEnd.Observe` calls FF6 ATB observers in registration order after the native action-end handler resets the gauge. It passes the unit and counter flag through. An action that bypasses this delegate requires its own completion signal.
- `DamagePopups.Observe` reports the created view, target, value, recovery and miss flags, and available hit type. Its source scope is restored on normal and exceptional exits. The source hook takes the function's `CreateDamageView(unit, value, hitType, isRecovery)` call, including a game's longer form with parameters after those (FF V adds a `MissType`), and the view's factory is found the same way (FF II adds `isPlaySe` to both). The direct view factory can still report a popup without hit metadata. A process-wide registration installs the native patches once for source-built plugins. Observers run in registration order and leave the factory result alone.
- `WideNumbers` shows numbers longer than the games have places for, in every FF I–VI game. `Damage(h)` gives a damage number past the five digits of its prefab more digits, which follow the ones before them through the number's animation. `Fields(h, digits)` writes HP, MP and level numbers smaller when they don't fit their field, from so many digits on (0: no longer). Both are placed in `Canvas.willRenderCanvases`, so the first picture is already right and a plugin needs no call per frame. A plugin that puts another font on a text calls `Release(text)` first. One plugin per process owns the hooks, and the others reach it through the AppDomain. The limits themselves, and when to ask, stay with the mod. A port asks with `"wide_numbers": true`. Harness: `widenumbers`, and `widenumbers fields [N]` measures every number on the screen against its field.
- `AtbDisplayHooks` resolves the ATB chant duration and the player gauge's input and draw phases. `TryGetChant` reads the current action and clock for a unit. FF4 can read the live clock when no duration hook attaches. FF5 offers the gauge boundary. FF1–3 skip ATB registration. A wait policy can use normal Harmony priority, a duration observer can use `Priority.Last`, and gauge callers can select `Priority.First` for the native input or `Priority.Last` for the final displayed value. Wait formulas, display choices, and rendering belong to callers.
- `BattleLedger` listens to `BattleLifecycle`, `BattleActionEvents` and `DamagePopups` and installs no patch of its own. It keeps the last battles' actions and hits for a bug report: see [Battle ledger and bug reports](../MODDING.md#battle-ledger-and-bug-reports-prkitbattleledgercs-prkitbugreportcs).

### People and actors of a ported event

- `SnesPeople` hooks `FieldNonPlayerAreaMoveController.WithinRange` (postfix) to keep a wanderer on its own ground, cell by cell; the game's own keep to a rectangle. A port's plugin without the event VM never installs it.
- `PrKit/Ff4/Vehicles.cs` hooks FF IV's `EscapeMoveChocobo` so a chocobo the package lists in `vehicles_stay` waits where the party got down.
- Script calls of the VM's: `KIT:actors` plays a plan of moves and poses (`SnesActors`), `KIT:walks <ids>` has the first of these who is with the party walk for it (`PartyFigure`), `KIT:snesev_run <address|event>` starts an SNES event from a script of the remaster's once that script is over, `KIT:rename <ids> <name>` renames characters.
- `FieldNonPlayer.EyeContact` decides whether the game turns who is talked to, and `FieldNonPlayerController` turns them back by itself afterwards. Someone the event itself turned is turned back by `SnesEventRouter.EventDone`.

### Marks on the world map

`PrKit.MinimapMarks` draws a mod's own marks on the world map, on the corner minimap and on the map menu, in every game. The mod sets `On` (its option; nothing runs while it is false) and `Source` (a map id to the marks of that world, each a position in the game's `gps_point` table or a parked vehicle), and calls `Tick()` once a frame. `Refresh()` redraws at once after a change. The marks sit above the towns' points and below the vehicles' and the party's, and hold with the high contrast minimap on or off. `Size`, `Fill` and `Rim` set the look. It installs no hooks.

### A mod's worlds on the map menu

`PrKit.WorldPictures` shows a mod's changed world maps on the corner minimap, on the map menu and on the bestiary's pages. The game's pictures are drawings of its maps, cell for cell: `Install(harmony, file)` reads which cell of the game's picture each cell of the mod's world looks like (`world_pictures.json`, written by the porter with the worlds) and `Tick()`, once a frame, swaps the picture that is shown for one put together that way. No picture ships. It works with the high contrast minimap. Its only hooks are on the bestiary (`LibraryMenuHabitatController.OnContentSelected`, a postfix on the pad's and the touch screen's).

`PrKit.KnownPlaces` lists the places of a mod's rooms there (FF IV). The game's rooms set their place's flag in their load scripts; a mod's rooms have none. `Load(file)` reads the flags of each area (`map_menu.json`, written by the porter), and `Tick()`, once a frame, sets those of the area the party has just come to. It installs no hooks.

`PrKit.DetailPage` is a window over the game's menus that tells all about one thing: a title, two columns of numbers, rows of facts, notes, a last line and a text. `Open(from, page)` draws it in the game's own frame, `Tick()`, once a frame, closes it on any button. `Apply(harmony)` keeps the menu behind from reading buttons while it is open and from the press that closes it (`MenuKeys.ApplyModal`). `PrKit.Ff4.DetailMenus.Install(harmony, file)` opens it in FF IV's menus with Select: gear in Items and in the Equipment list, spells in Magic. It adds "Details" to the button hints there. What the pages say is the port's file (`detail_pages.json`; its shape is in the class's comment). Harness: `detailpage`.

`PrKit.ScanEntries` puts a scanned monster into the bestiary, as some SNES mods do (in the game only a win does). A port's `combat.json` asks for it: `"scan_entries": {"never": [monsters], "says": "<message>"}`; the message follows what the scan tells. It hooks `ScanBattleFunction.AddDisplayMessages`. Harness: `scanentries`.

`PrKit.Events.SaveMarks` writes words beside a file of the save list, by the event switches saved with it: a mod's New Game+. The event package asks for it: `"save_mark": {"switches": [126], "says": "New Game+"}`. It hooks `SaveListController.SetContentData`. Harness: `savemark <slot>`.

`PrKit.FighterGlow` colors a party member's fighter by the conditions on him: the outline glows and fades in a color, and a condition can color the face. It hooks nothing: `Load(<json>)`, then `Tick()` every frame sets the six skin color slots of the fighter's material (the outline takes the sixth) and leaves them to the game when it paints a condition itself. Harness: `fighterglow`.

### Places the world map names

`PrKit.MapPlaces` decides which places the world map names, in every game: the rows of the map menu's list, and the bright points there and on the corner minimap. The remaster names a place once the party has been there. A mod whose world is open from the start sets `Named` (a `gps_point` id to true, false, or null for the game's own answer) and calls `Apply`. It is asked on each load of a world map and changes only what the map shows: no story flag is set. A place it names is on the map from the start, also where the game holds the point back for a part of its story.

With `Apply`, a world map also always shows its own world. The game picks a map's picture and points by an event command, and FF V's third world runs that command by story flags alone. A mod that sets none of them saw the second world's map there.

The harness command `mapplaces [menu]` lists the points and the open menu's rows.

### FF6 Coliseum

`SnesColiseum.Apply` gives the remaster's Coliseum a mod's own table (`SnesColiseumMod.Match`) and, when the mod asks for them, the SNES menu's rules. Each option is off until it is set.

- `Wagerable` leaves items out of the wager list. `FormatPreview` adds the prize to the wager's description line.
- `PrizeColumn` turns the list into one wager a line with its prize beside it. The remaster's list is a grid of two columns, both of wagers. Each wager is followed in the list by an entry of its own for the prize, whose content ID is the wager's, negative, so the grid draws, scrolls and pages as it always does. The cursor stays on wagers, a prize shows no count, and a click on a prize picks its wager. The text is the game's own `GetRewardItemName`, so a hidden prize reads as question marks. `NoPrize` names a wager that wins nothing.
- `FinalWager` takes the way back out of the fighter screen, where the opponent is shown, and its key from the help line. The remaster's question before that screen can still be declined.
- `CanRun` decides whether the party may run from a match. The remaster lets it and keeps the wager. Call `SnesColiseum.Update` each frame.
- `Hooked` and `Wanted` count the hooks installed and asked for. The harness commands are `coliseumfocus`, `coliseumstate` and `coliseumclick <wager> [prize]`.

### FF6 command usability

`SnesCommandAvailability.Register` observes the FF6 engine's `IsAvailable` result. Return null to abstain. The highest-priority decision wins, and a denial wins at equal priority. Every policy sees the same incoming value. Source-built plugins share a dispatcher and policy order for each site. Use `RegisterRelease` for `IsCommandRelease`, which controls whether a command is listed.

### Battle lifecycle

Call `BattleLifecycle.Update()` once from the mod's runner, before features that consume battle state. `Current` holds the sampled active battle. An exit is delivered before the next entry. The exit carries the most recent terminal judgment, with `None` for an exit whose judgment was unavailable.

`FormationReady` follows entry once enemy units exist and the formation row is available. Encounter scripts can omit that row, so a caller can set the frame limit for waiting once enemies exist. Formation and sprite construction are earlier native phases.

`ObserveVictory` installs an observer on the native victory-result entry. It runs before the game's reward calculation and has been verified on FF6. The install result enables the caller to retain a fallback if a game build lacks the patch site. Victory observation and reward policy use independent registrations.

### Battle construction

`BattleConstruction.ObserveFormation` runs after the native controller initializes the formation. `ObservePlayer` and `ObserveEnemy` run after the corresponding native combatant data is constructed and provide its sprite entity. A successful registration returns `true`. The kit selects the sprite parameter types for the current game. Battle Options uses these phases for backgrounds and sprite placement.

### Scripted encounter parties

`ScriptedEncounters.Register` installs one dispatcher across source-built mods. Each policy receives the command kind and a read-only snapshot of the party slots. `Encount` exposes up to four slots and `EncountBoss` exposes one. Return `null` to abstain or return the same number of slots and an optional completion callback. The highest-priority applicable policy owns the whole list. Equal priorities use registration order.

The game reads the selected party IDs and returns its usual interpreter result. The finalizer restores the original slots in the captured array. The completion callback runs after restoration when the native command ran and returned normally. Worlds Collide uses it to remember encounter origins and location rules.

### Save roster readiness

`SaveRoster.Current` reports a populated owned roster on an active field outside battle. Call `SaveRoster.Install` during FF6 plugin startup to track native save reads and map restoration. Each read that reaches restoration advances `RestoreRevision` once, including repeated loads of the same slot. A fresh game can also expose a ready roster. Installation failure leaves the active-field and populated-roster checks available.

Use this snapshot for roster repairs and keep early load hooks for work the game needs before deserialization, such as seed selection. Consumers retain their own retry cadence and script guards.

### FF6 accessory-only equipment check

`SnesEquipmentAccess.Register` shares one dispatcher at the equipment provider's virtual entry. It calls the original with the character status ID and gives every policy the native result. Return `null` to abstain, `true` to restrict the character to accessories, or `false` to allow all slots governed by this check. The highest-priority decision wins. A restriction wins at equal priority.

The vtable installer matches the native method's metadata and code pointer. Methods that share the compiled code body continue to use that body directly. Call `RetryWhenReady` from the mod runner if the provider initializes after plugin startup.

`UmaroEquipment.Apply(harmony, isEnabled)` is the ready-made policy for a mod that lets Umaro wear weapons and armor: it answers `false` for him through `SnesEquipmentAccess`, and takes his gear off before the airship's two native unequip services run, since those skip him. The harness command `umarogear` reads the menu's answer, his place and his weapon.

### FF6 act creation

`BattleActCreation.Observe` shares one prefix on the game's `FunctionProvider.CreateActFunction` (FF IV-VI). Observers run in registration order after normal-priority prefixes and just before the native provider. They can read the `BattleActData` attacker, command, abilities, and targets, and update their own bookkeeping. The provider retains ownership of the act and its result.

### FF6 enemy ability and target inputs

`EnemyActInputs.Register` runs at the normal prefix priority on `ActSelectEnemy.CreateActData(int, BattleUnitData[], ActType)`. The SNES AI host runs first and matches its pending target plan to the original ability ID. The policy receives the enemy selector, that ability ID, a read-only snapshot of any supplied targets, and the act type. Use the selector to read the acting unit or the attacker for an interrupt.

Return null to abstain or return an ability ID and one target decision. Set `ReplaceTargets` to false to keep the incoming array. Set it to true to supply explicit targets, or pair it with a null target list to ask FF6 to select targets. The highest-priority valid policy owns both arguments. Equal priorities use registration order. Invalid decisions and callback failures leave the inputs available to the next policy. FF6 receives the incoming arguments when no policy chooses a replacement.

FF6 looks up the chosen ability and uses it to select targets when the argument is null. Confusion takes its own targeting branch and Temptation can substitute an ability there. The constructor builds the act and fills empty targets through `ActUtility.GetDefaultTarget`. When the SNES AI host supplied a plan, it still constrains the act to the script's targets where applicable after construction and during target extraction.

Manual player selection opens the battle command UI and submits the UI's acts through `ActSelectPlayer.DecisionDelegate`. Auto-battle replay builds an act through `ActSelectAuto.CreateActDataAuto(BattleActData)`. Both have their own selection flow. Provider-entry observation and follow-up queue submission happen at their separate boundaries.

### FF6 follow-up act submission

`BattleActQueue.ObserveSubmission` observes the three-argument `BattleActExection.SetBattleActData` after normal-priority prefixes. The callback receives the base act, follow-up act, and weapon flag. Observers run in registration order and should leave both acts alone. Diagnostics see the arguments the engine is about to receive, including any edits from earlier prefixes.

The callback reports a submission attempt. The normal branch delegates the follow-up to the one-argument `SetBattleActData`. In a dual-wield sequence the executor can insert a weapon follow-up before a pending interrupt, or decline the submission if that interrupt is missing. Later, `InitPrepareState` selects an act from the queue and sets `InStagingBattleActData` before it calls act creation.

### FF6 periodic status effects

`StatusTickHooks.RegisterDamage` receives the condition instance, a Poison flag (false for Sap), and the game's amount. Poison reads rate type 1 inside `GeneratePoisonDamage`. The ability's standard-value mode uses its added hit rate as a flat amount, a percentage of current HP, or a divisor of maximum HP. The generator then applies Poison's elemental response, updates HP, and creates the popup. Sap reads rate type 4 inside `GenerateSlipDamageTo` and applies the result as HP damage.

`RegisterRegen` receives the unit and the current `healValue` at `GenerateRegeneHeal`. The native amount for Regen (rate type 3) and Sap starts with maximum HP times the unit's Vitality for party members or level for monsters, divided by 1,000. Both use a 90–110% roll. Sap halves the base amount. The rate calculation clamps to 1–255 for Regen or 1–127 for Sap and rounds down. Regen computes its rate and applies any native doubling in `Update` before checking for a tick. The hook runs at delivery. FF6 still handles Zombie inversion, the HP limit, and the popup.

`RegisterInterval` receives the unit, the native interval kind, and seconds from `BattleUtility.CalcATBProgressCycleForVital`. Kind 1 is Poison, whose condition caches the threshold on application and recalculates it after each tick. Kind 2 is shared by Regen and Sap, which read it in their updates. Native ATB starts each effect at half the interval. The Regen method `CalcGenerateRegeneCycle` has no direct callers in the verified FF6 build. Gradual petrification and the stop-and-damage condition use other kinds.

Each site installs independently. Return null to keep the incoming value. The first valid answer in descending priority wins, with ties in registration order. Zero is an amount and intervals must be positive and finite. A failed callback leaves the incoming value available to the next policy.

On SNES, the status clock queues command `0x22` at C2/5B4F. The command at C2/500B uses `min(255, floor(MaxHP * Stamina / 1024) + 2)` as its power before damage or healing resolution. Poison damage grows through a separate counter. At normal speed the clock schedules Regen or Sap every 512 frames and Poison every 1,024 frames, with a randomized starting step and changes for Haste, Slow and Stop.

In Pixel Remaster, the kit advances the SNES clock at `BattleConditionController.Update`, then sets the Regen, Sap, and Poison counters before their native threshold tests for units in its four party and six enemy slots. The clock owns cadence for those units, including when an interval policy comes from another source-built plugin. Amount policies still run at native delivery. Outside those slots or with the SNES clock inactive, the native interval policy applies.

### FF6 status attempts and changes

`StatusChanges.RegisterForcedMiss` shares one postfix on FF6's `AddConditionFunctionSerial.CheckForceMissCondition`. It runs before other postfixes and gives every policy the attacker, the target, the condition, and the native answer. Return null to abstain, true to force a miss, or false to clear a native forced miss. The highest-priority decision wins. A forced miss wins at equal priority, and later policies at that priority are not asked. `AddConditionFunction.Calc`, `AddConditionMultiFunction.Calc`, and `AddConditionMultiExFunction.Calc` call this check.

`ObserveAttempts` reports each condition considered by `AddConditionFunction.Calc` and `AddConditionMultiFunction.Calc`. For each condition the engine calls `CharacterParameterBase.IsAddable` first. A condition already in the list is refused unless its `overlapped_type` is 1, and the outcome is `AlreadyPresent`. The forced-miss check comes next and gives `ForcedMiss` with the winning policy name, `native`, or `unregistered` for a postfix outside the dispatcher. The function's `ResistanceConditionList` comes next unless the ability's content flags ignore resistance, and a value of 1 gives `Resisted`. A condition that passes these checks is `Landed` when the function's result hits, or when the multi-status function keeps it in `addConditions`. Otherwise it is `RolledOut`. When the single-status function takes the Undead override instead, the outcome is `Redirected`. `AddConditionMultiExFunction` uses `BattleUtility.IsAddable` and is not observed.

`Observe` reports changes to a battle unit's `CurrentConditionList` as counts before and after, with `Entered` and `Left` for presence. The kit records the list on a boundary's entry and compares it when the outermost boundary for that unit returns:

| Reason | Native boundary | How changes reach it |
| --- | --- | --- |
| `Attempt` | `AddConditionFunction.UpdateParameter`, `AddConditionMultiFunction.UpdateParameter` | A hit adds the condition when `IsAddable` allows it. Outside battle the function also calls `ConditionUtility.Conflict`. |
| `Cure` | `RecoveryConditionFunction.UpdateParameter`, `RecoveryConditionMultiFunction.UpdateParameter` | Curing abilities and items. |
| `Forced` | Both `InterruptAddCondition` and both `InterruptRemoveCondition` overloads | Mod and engine requests. An add skips the resistance list and the forced-miss check, then runs `ConflictCondition` and `CheckConditionFunction`. A remove calls the private `Remove`. |
| `Triggered` | `BattleConditionController.Recovery(unit, untilType)`, `BattleConditionFunction.Recovery(untilType)`, and `NaturalRemove` with hits on record | The two `Recovery` calls end conditions whose `until_type` matches an action's event and reach `NaturalRemove`. A hit does not call them: it raises the function's `NumberOfExecutions`, and the next `UpdateCondtitonRecovery` removes an `until_type` 9 condition (hit or time, such as Sleep) once that count is above zero, or an `until_type` 8 condition once it reaches the ability's count. `Detail` holds the until type. |
| `NaturalEnd` | `BattleConditionFunction.NaturalRemove` with no hits on record, outside a `Triggered` scope | `UpdateCondtitonRecovery` ends a condition by time or roll. `Detail` holds the condition's `until_type`. |
| `BattleEnd` | `BattleConditionController.BattleEndRecoveryCondition` | Every unit's list is compared when it returns. |
| `Unknown` | The sweep after `BattleConditionController.Update` | Any other writer, reported once per frame while battle time runs. |

The first time the kit sees a unit it records the list as the baseline without reporting it, so the statuses a battle starts with are not reported. `BattleConditionController.Init` clears the records. Removal reasons come only from the boundary that made the change. Displacements by `ConflictCondition` inside a boundary carry that boundary's reason. Outside battle the observer is silent.

Source-built copies share one installation through a subscription delegate that uses only BCL, Harmony, and game types. A required hook that fails to install makes the registration return false and leaves the native method in place.

`StatusChanges.Immune(parameter, condition)` answers whether a fighter's resistance table keeps a condition off it. `InterruptAddCondition` doesn't ask that table, so a mod that gives a condition directly asks first.

### FF6 what an ability does

`BattleFunctions.Of(ability)` (or an item, or a function group id) reads the function group once and answers what it does: `Inflicts` and `Cures` (conditions), `RestoresHp`/`RestoresMp`, `DrainsHp`/`DrainsMp`, `Removes` (takes targets out of the battle), `Revives`, and `OnlyHitsAndStatuses` for a group with nothing but damage, healing and conditions. Don't read `condition_group_id` for this: that column lists the conditions that stop the ability from being used.

### FF6 the esper worn, changed in battle

`BattleEsperLine.Register(harmony, (character, step) => esper)` asks the mod for another esper when the player presses Left (-1) or Right (+1) on the esper's line of the battle Magic menu. The answer is a magicite content id, 0 for none, or null for no change. The kit puts it on the owned character (an equip rule can still refuse), draws the menu again and leaves the hand on the line. `Owned`, `Worn` and `WornByOther` help with the choice; the order and who may wear what are the mod's. Harness: `esperline [left|right]`. Offline evidence: the menu's `ShowUseSelect` fills the line from the character's `MagicStoneId` and opens on the spells; `UseSelectUpdate` goes up to the line with or without an esper. Not yet run in the game.

### FF6 Sketch's damage inputs

`SketchDamageInputs.Apply` gives a Sketch the caster's level, attack and Magic. `ApplyHigher` gives, for the sketched monsters a mod picks, the higher of the monster's and the caster's level and Magic, and leaves the attack the monster's.

### FF6 battle opening

`BattleOpening.RegisterType` chooses a battle's encounter type, and `RegisterGauges` sets the starting ATB gauges. Both use FF6's opening order, verified in game:

1. `BattlePlugManager.Init` makes a new `BattlePopPlug` whose cached type (`fixedPreeMptiveState`) is `Non`.
2. `BattleProgressATB.Init` zeroes every gauge in `AddGaugeStatus` and calls `SetPreeMptive`. Its `BattlePopPlug.Calculation` rolls the type while the cache is `Non`. `GetWeight` multiplies the monster party's six pattern flags by the `HIGH_WALKING_*` or `LOW_WALKING_*` constants, chosen by comparing average levels. It zeroes side attack for a lone party member (except party 470) and pincer for a lone monster, and lets `PassiveContentManagement` (relics) adjust each weight. `CommonUtility.GetRandWeight` then picks the type, and the result is cached. `SetPreeMptive` gives each unit a random gauge from `ACCUMULATION_ATB_<type>` or `ENEMY_ACCUMULATION_ATB_<type>`. A 0,0 range leaves the gauge as it is.
3. `BattleController.InitBattleFormation` reads the cache through `Calculation`, forces a side attack for battle flag 27, and calls `SetPreeMptive` again. That call reads the cache once more and sets the gauges for the last time. The formation then turns for a back attack, pincer, or side attack.

A type policy runs in a `Calculation` prefix while the roll is pending. The highest-priority non-null answer is written to the cache, and the native method returns it without rolling. Battle flag 27 still applies afterwards. `TypeDecidedBy` names the deciding policy, or `native`. A gauge policy runs once per battle, after the `SetPreeMptive` inside `InitBattleFormation`, and receives the type, the units, and each unit's current gauge. `Set` takes a 0-100 value. A unit keeps the value from the highest-priority policy that set it. Units no policy sets keep the native range. `BattlePopPlug.ChangeState` and `GetResult` share their code with unrelated accessors, so the kit reads and writes the field and does not patch them. A required hook that fails to install makes the registration return false and leaves the native opening in place.

### FF6 counters

`Counters.RegisterEligibility` decides whether a unit may counter an act, and `Counters.ObserveFiled` reports each counter a unit queues. Both use FF6's filing order, verified in game:

1. `BattleActExection.InitCounterAI` calls `CounterModule.InitCounterAI(act, actFunction)`, which walks the act's function groups and calls `InitCounterAI(act, group)` for each.
2. For each target in the group's calc results that hasn't queued a final attack, the module calls `SetFinalAttack`. A monster counts only while its AI core is alive. Then, when the serial battle utility allows it, the act isn't a counter (`isCounter`), and `IsCount` is under the per-battle limit, it calls `SetRecevieAbility`, `SetCounter`, and `SetRecoveryCounter`, in that order.
3. `SetCounter` is the only caller of `IsCounter`. `IsCounter` answers no for a Miss and for a unit that can't act (unless the game is over), and otherwise yes while the unit has fewer than two queued counters. `SetCounter` then skips abilities on the misc asset's exclusion list and adds a `CounterCalcInfo` to `calcResults`. `ExecuteCounter` runs the queue later.

An eligibility policy runs in an `IsCounter` postfix at `Priority.Last` and receives the unit, the act, the hit type, the native answer, and the unit's queued counters. Every policy is asked. The highest-priority non-null answer wins, and a refusal wins a tie at equal priority. The exclusion list still applies after a yes. A filed observer runs in a `SetCounter` postfix when `calcResults` grew during the call. `CounterModule` is a `MonoBehaviour`, so the hooks check it with `is null`: its `== null` reports a live module as destroyed inside the patch. `CounterModule.Clear` and `ResetCount` share one body, so the kit doesn't patch them. A required hook that fails to install makes the registration return false and leaves the native counters in place.

Cover, reflect, and the Black Belt counter have their own phases: see [FF6 targets, cover, reflect, and Black Belt](#ff6-targets-cover-reflect-and-black-belt).

### FF6 targets, cover, reflect, and Black Belt

`BattleTargets.Register`, `BattleCover.RegisterGuard`, `BattleCover.ObserveCovered`, `BattleCover.ObserveHits`, `BattleReflect.ObserveReflected`, and `BlackBeltCounters.RegisterChance` follow FF6's target order, verified in game:

1. Every battle function that picks targets calls `TargetFunction.CommonExtractTarget`. Its callers are `BattleFunction2.FixedTarget` (through `ProtectExtractTarget`), the recovery functions, Scan, the jumps, the unique-ability provider, `BattleFunctionIndirect.HitCalc`, and `BattleFunction41`. It calls the FF6 `SerialBattleUtility.CommonExtractTarget` through the vtable, which ends in `TargetFunction.ExtractTarget`.
2. `ExtractTarget` takes the default targets, applies confusion, and moves an act off dead targets (`SingleTargetRedoSelect`, `TargetAttackChangeByUnableFight`). For an ability with a process program, it asks the unique-ability provider. Then it calls `ChangeForciblyTarget`, `CheckAndOverrideToReflectAct`, Runic (`ChangeTargetUnitsMagicSealSword`), and `CheckRandamAct`, in that order.
3. `CheckAndOverrideToReflectAct` calls `OverrideToReflectAct` once for each target that has Reflect, unless the ability or item ignores it. When the caster and the reflecting unit are on the same side, the act bounces to a random unit of the other side. Otherwise it bounces back to the caster. The bounced units go to `ReflectedTargetUnitDatas` and replace the reflecting unit among the targets.
4. Only `BattleFunction2.FixedTarget` calls `ProtectExtractTarget`. After `CommonExtractTarget`, for an act left with one target, it picks a guard: `ProtectTarget` for jobs with innate cover, otherwise a knight (condition `TipsForKnights`) for a Near Fatal ally. It writes the guard with `BattleActData.SetProtectData`. `BattleFunction2.HitCalc` then computes all the act's hits.
5. After a physical hit (`GetForAiType` 1), `ActSelectPlayerController.ActSelectReceivedDamage` tries Interceptor's counter, then `GetSpSwordSkyCounterAct`, then `ActUtility.GetBlackBeltCounterAct(attacker, target)`. That method counters when the target is on the attacker's other side, has condition `BlackBelt` (613), and rolls `random(100) < 75`. The 75 is a literal, not `BattlePassiveConstants.BlackBeltCounterPercentage`. The counter is `BattleProvider.CreateFightActData(target, attacker, Interrupt)` with `isCounter` set.

A target policy runs in a `CommonExtractTarget` postfix at `Priority.Last`, after Reflect and Runic, and receives the act and its targets. The highest-priority answer with at least one unit replaces the targets through `ChangeTargetUnits`. Null or an empty answer keeps the game's targets. Cover is chosen after this, from the policy's targets.

A cover policy runs in a `ProtectExtractTarget` postfix at `Priority.Last` for each act left with one target. It receives the act, the target, and the game's guard, or null. It returns null to keep the game's choice, `CoverChoice.None` for no cover, or a guard. The highest-priority answer wins. The kit writes a new guard with `SetProtectData` and makes it the act's only target. To remove the game's cover, it clears `ProtectedTarget` and `ProtectUnitOthers` and puts the target back. A covered observer then receives the guard, the covered unit, the game's guard, and the deciding policy, or `native`. A hit observer's `begin` and `end` run around `BattleFunction2.HitCalc` for every covered act, whoever chose the guard. `begin` runs in a `Priority.First` prefix and `end` in a finalizer, so `end` also runs when the calculation throws.

A reflect observer runs in an `OverrideToReflectAct` postfix and receives the act, the reflecting unit, and the units the act bounced to.

A Black Belt policy replaces only the 75% roll. A `Priority.First` prefix on `GetBlackBeltCounterAct` asks the policies only when the game would roll. Every policy is asked. The highest-priority answer wins, and a refusal wins a tie at equal priority. A yes builds the game's counter act, and a no returns none. When every policy abstains, the game rolls. `BlackBeltCounters.LastDecidedBy` names the deciding policy of the last check that reached the roll, or `native`.

None of these methods shares its code with another method. A required hook that fails to install makes the registration return false and leaves the native phase in place. `SnesAiHost` still narrows a planned enemy act with its own postfixes on `CommonExtractTarget`, `ExtractTarget`, and `UniqueExtractTarget`. They run before a target policy.

### Equipment effects

Use `EquipmentEffects.WornFunctions(character)` for effects that follow a character's current gear. It reads the weapon and armor wear groups from the active master tables and returns every populated function slot, including all three values. Game-specific code decides what each function means and how multiple pieces of equipment interact.

`EquipmentMpCosts.Apply` takes the game's MP cost provider and the wear function and ability IDs used by its equipment data. It applies the one-MP effect before the half-MP effect, rounds halved costs up, and preserves free spells. FF6 ports can opt in through `PrKit.Ff6.SnesMagicCosts.Apply`. The FF6 porter already emits abilities 291 and 292 from the SNES relic flags, so the same hook handles any item that receives those effects.

### FF6 hard-coded item tables

FF6 keys some equipment and item effects on IDs in code. `ItemTables.Remap(harmony, owner, table, priority)` takes the table's game type and member, its kind (`Id`, `Array`, or one key of a `Dict`), the items the caller expects it to hold, and their replacement. Each item is an `ItemRef` with both its weapon or armor ID and its content ID, because the game uses either, table by table. The kit owns the interop and the caller keeps its data.

`ItemTables.Classify` reads the IL2CPP field flags and separates the two cases:

- A static field the game reads at run time (`static readonly int[]`, a `Dictionary<int, int[]>`, or a static `int`) is written once. The kit runs the class's static constructor and reads the native contents. It writes only when every positive native value is one of the expected items in one ID space, and it writes the replacement in that space. An empty replacement for an `Id` writes -1. `Update` retries a table whose class or dictionary key is not ready and rewrites a table that a late static constructor reset. A table changed outside the kit is left alone and reported as `Unexpected`.
- A compile-time constant has no storage and writing one crashes the game. The kit compares its value with the expected items and remaps it at a verified reader. A constant with no verified reader stays native and reports `Unsupported`. A constant whose replacement equals its expected items reports `Unchanged` and installs no hook.

| Constant | Verified reader | What the hook does |
| --- | --- | --- |
| `SerialBattleUtility.ArmorIdHornOfDragon` (120) | `SerialBattleUtility.CanContiniusJumpAttack` compares the armor ID in both accessory slots with 120. | A `Priority.First` postfix returns whether the unit wears a replacement item in any equipment slot, because a remapped item may be another kind of armor. Later postfixes see that answer. |
| `Tamanosuzu.HealingItemId` and `SpcialFlagData.HealingItemId` (content 328) | `Tamanosuzu.CheckUseItem` gates on `SpcialFlagProvider.IsMoveHealing`, collects wearers in `UseEquipmentTamanosuzu`, and heals each valid wearer by `NaturalVitality / 4` through `GiveHealToPartyCharacter`. | `IsMoveHealing` and `UseEquipmentTamanosuzu` take the party by reference and cannot be patched. A prefix runs the same steps with the replacement items: the party from `GetDuringTheMoveList`, the native `CheckCharacterInvalid`, and the native heal. The result is true when anyone wears a replacement. A postfix cannot cancel this effect, because the heal runs before the method returns. |
| `SpcialFlagData.DashItemId` (content 329, Sprint Shoes) | `SpcialFlagData.CanDash` gates on the map, then looks for 329 among the party's equipment in the closure `<CanDash>b__19_0`. | The closure takes one equipment `KeyValuePair` by value, and Il2CppInterop's trampoline for that parameter throws on every call, so it must not be patched. An item's content ID comes from its `Content` master reference, so a `Priority.Last` prefix on `CanDash` swaps that reference: each owned character's equipped replacement item reports 329, and a native 329 that is not a replacement reports content 1. The master data is never written. A finalizer puts the IDs back. |
| `SpcialFlagData.NonEncountItemId` (321, Moogle Charm) and `EncountDownItemId` (322, Charm Bangle) | `IsEncount` and `GetEncountValue` (the step value / 1.5) look for them through closures like `CanDash`'s. Both, and their caller `EncounterLot.CheckEncount`, take the party by reference and cannot be patched. Each step calls them from `FootMonitoring.ImmediatelyBeforeMoveingAction`, which first copies the party with `SetupCharacterData`. | A `Priority.Last` prefix on `ImmediatelyBeforeMoveingAction` lends the IDs as for Sprint Shoes. An item in both replacements reports 321. The finalizer restores the owned items and the step's party copies. The save screen's `SaveContentController.SetData` calls keep the game's IDs. |
| `PassiveContentProvider.ContentIdAlarmPiercing` (324) and `ContentIdGaleHairpin` (325) | `GetPreeMptiveWeight` collects the targets' equipped content IDs. Unless told to skip it, 324 returns 0 for back and pincer attacks (states 2 and 4). Then 325 with `preeMptiveFlags[1] == 1` gives `Max(base - 13, 0)` for state 0 and `Min(base + 13, 100)` for state 1. | Every argument is by value, so one prefix runs the same steps with either constant's replacement items. An unclaimed constant keeps its own ID. |
| `UniqueUpdateParameterProvider.ItemIdSuperBall` (item 19) | `UseItemSuperBall` decides whether `HitCalc` runs `HitCalcSuperBall`. The battle overload of `UpdateParameter` checks the item inline and lowers the target's temporary parameter 2 by the damage. It reads the item for nothing else. | A `Priority.First` postfix answers `UseItemSuperBall`. Around `UpdateParameter`, a prefix sets the provider's item to null for a native Super Ball that is no longer one, or lends a replacement item the Super Ball's `Item` master. A finalizer restores both. |

A mod needs every one of these tables, not only those of the effects it moved: a new item in an old slot gets the old effect. `tools/port_item_tables.py` lists them all with the SNES item bit or weapon effect each stands for, and `tables(game, mod, rules)` writes the mod's list from its item data. `ItemTableData.Read` and `Claim` load it in the plugin. It leaves out better Steal, better Sketch and Umaro's two relics, which its one user (T-Edition) has its own rules for, and three effects no mod of it has moved (heavy gear, double EXP, double gil).

Some effects have no field at all: the ID is a literal inside a method. `ItemTables.Relics.cs` lists each one under the type and member a claim names it by, with the game's own IDs.

| Claim | Game IDs | What the hook does |
| --- | --- | --- |
| `PassiveContentProvider.GetExp`, `GetGil` | content 327; content 239 | A postfix gives the doubled or the plain amount. |
| `PassiveContentProvider.GetMPDiameter.One`, `.Half` | content 305; content 304 | A postfix works the cost out again: 1, half rounded up, or whole. |
| `SerialBattleUtility.IsSecondlyAttack`, `IsDisorderlyShootAttack`; `EquipmentAbilityData.ProofOfEveryoneBiographyContentId` | armor 112; armor 114; content 310 | A postfix answers for the replacement items in any slot. |
| `EquipmentAbilityData.SettingStrongestEquipContentId` | content 307, 308, 317 | A postfix says which items make the equipment menu optimize the hands again: relics only, as on the SNES. Any other item with one of the three effects would be picked, ask again and be picked again until the game closes. |
| `JobInfomationData.MedalContentId` | content 317 | The ID is lent around `CanEquipped`. The game's lists of what the medal opens stay its own. |
| `CalcControllerProvider.GetStealStatus` | armor 102 | The ring's `Armor` master is lent to an accessory slot for the call. `StealExecution`, which holds the roll, returns a value tuple and must not be patched. |
| `UniqueUpdateParameterProvider.HitCalc` (Sketch), `UserAddConditionFunctionSerial.CheckHittable` (Control) | armor 23; armor 27 | The doubled chance is made on the roll that follows (`CommonUtility.GetRandPlus(100)`), because `HitCalc` can't be patched. |
| `ActSelectUmalo.Init.Orb`, `.Ring` | content 296; content 297 | A postfix sets `umaloType` again. |

A few static fields can't name every replacement: an accessory list holds armor IDs and is matched with the accessory slots only, and an `Id` field holds one ID. When a claim asks for more, a reader hook sits beside the field (`Engine.Beyond`).

`ItemTables.Claim(harmony, owner, tables)` makes a list of tables the whole of an owner's claims, for a mod whose items change with the seed, and `ItemTables.Read` parses the list `tools/item_tables.py` writes. That tool names the effects, knows which SNES item bit gives each, and compares the mod's ROM with the vanilla one: a mod passes data and needs no table of its own. `ItemTables.SetInnate` names items that count as worn although no slot holds them.

Three effects of the SNES item record exist nowhere in the remaster: "evade at random" (byte 12 bit 2, only the Beads have it), Reflect at low HP (byte 13 bit 2) and criticals for 28-35 MP (weapon special 15); no item of the original game has the last two. `SnesItemEffects.Apply` plays them for the content ids a mod sets in `RandomEvade`, `LowHpReflect` and `DearCriticals`, which `item_tables.wearers` lists. Call `SnesItemEffects.Update()` every battle frame.

### Statuses at the start of a battle

A mod that gives a status before anyone has acted (`BattleConditionController.InterruptAddCondition` as the battle opens) calls `EarlyStatusEffects.Apply(harmony)` once. When a status's effect starts, FF VI asks whether the last act's effect was cut short, and with no act yet it throws every frame: the battle stands still. Only statuses whose effect colors or shakes the bearer do it, so a test with Slow or Regen doesn't show it. `SnesSosConditions` calls it for the SOS equipment of a wearer who walks in Near Fatal, which the SNES checks in the battle's setup too (C2/24AF); the mod's runner calls `BattleLifecycle.Update()` for that.

`BattleConditionController.Init` is no place for a battle's setup: the game's compiler copied it into `BattleController.InitBattleData`, so a hook on it installs and never runs. `BattleController.InitArBattleRecoveryCondition` runs right before the copy, with the fighters and their equipment there and no status started: `SnesEquipmentStatus` takes away there what the worn gear makes its wearer immune to.

### Spells cast from the battle Item list

The SNES lets any item but a consumable cast a spell from the Item list. The remaster's `weapon` and `armor` rows can say that (`trigger_ability_id`, `destroy_rate`), its `item` rows can't, and a Tool or scroll must keep its `item` row for Tools and Throw. `item_identity.usable_twin` adds an armor row with the item's own name, and `BattleItemCasts.Apply(harmony, twins)` offers it in the Item list while the party owns the item. The game casts it and rolls whether it breaks as for any armor. `FixedStatusInfo.UseItem`, the battle's record of what was used up, then gets the item instead of its twin.

`EquipmentSpellLearning.Apply` takes a third argument, the items that teach a character their spells though no slot holds them.

Do not patch a method that takes a struct such as `KeyValuePair<EquipSlotType, OwnedItemData>` by value. Il2CppInterop's native-to-managed trampoline throws a `NullReferenceException` on every call, including the game's own calls. The same goes for a method that returns a `ValueTuple`.

The highest-priority claim on a table owns it, and equal priorities keep registration order. Other claims report `Yielded`. Every write is checked against the native contents read before the first write, so a new owner never has to match an earlier owner's values. `Release` hands the table to the next claim or restores the native contents, and a released constant's hook abstains. `State` returns one claim's state and `Report` lists every claim. Source-built copies share one engine through an AppDomain command delegate that passes only BCL and Harmony types. A reader hook that fails to install reports `Failed` and leaves the game's own check in place.

### Numbers written into the game's code

`NativeLiterals.Set(method, original, value, count)` changes a number the compiler wrote into a method's machine code (`cmp ebx, 9999`). Neither the master data nor a Harmony hook reaches such a number: a postfix sees the result after the limit was applied. The method's extent comes from the DLL's own unwind table. If the number doesn't stand there exactly `count` times, nothing changes and the answer says why. A later `Set` moves the same places to another number. Call it at load, not while the method runs.

`HitLimit.Set(max)` (FF6) uses it for the most one hit or heal can do. The `MAX_HIT_VALUE` constant in the data is only read by one status-spell function (`BattleFunctionMagicDuplation`): 9999 stands in the calculators for physical hits, spells and percent damage, Throw, the Dice weapons, the Super Ball and fixed heals, and in the number shown for a heal. It changes all of them or none, and sets `BattleCalcRules.MaxValue`, which `BattleCalcs` and `SnesHpAmountCap` keep to. The mod passes its own limit (T-Edition: 32000, from its `MAX_HIT_VALUE`). A number of five digits also needs more digit slots in the damage prefab (T-Edition's `TedDamageDigits`).

`MagitekStrike.Set(ability)` (FF6) names the attack a fighter in Magitek armor makes when the game picks for it (auto-battle, confusion, berserk, a Mimic of a plain attack). The game uses ability 218, Fire Beam, by its number; T-Edition has another attack there.

`DrainWeapons.Apply(harmony, rules)` (FF6) names the weapons whose hits take MP (the game: content 116, the Soul Sabre, by its number) and lifts the limits on a drain: the game never lets the Blood Sword (content 112) do more than the HP its wielder is missing, nor the Soul Sabre more than the target's MP. The drain itself is data (wear function 13).

`StrikingHand.Arm` (FF6) is the hand of the strike being worked out, and `StrikingHand.Weapon(provider)` its weapon. Use them in every hook on `GetFightStatus` that depends on the weapon: `CalcInfo.userWeapon` stays the right hand's for both strikes of a fighter with two weapons. The hand comes from the running act (`BattleActData.GetFightAttackArmType`), as the game's own calculation and drain function take it.

`InterceptorCounter.Set(first, second)` (FF6) names the two attacks Interceptor counters with after a block (the game: abilities 226 and 227, by their numbers).

`DamageIncrements.Applied(calc, critical)` (FF6) lists the attacker's bonuses the game has multiplied into a physical hit (a jump 1 step, with a spear 2; Berserk 1; a critical hit 2), and `DamageIncrementRules.Factor(added, applied)` gives the correction to the SNES's sum: each step adds half of the base hit, so Berserk with a critical hit is x2.5 there and x3 in the game. `added` is for steps the game doesn't apply, such as Morph's once the mod has taken the game's x2 out. The bonuses that depend on the target (a hit in the back, weapons with a bonus on some targets) are a second group that multiplies in both games.

`TwoHandGrip.Apply(harmony, on, attack)` (FF6) replaces the doubled attack of a weapon held in both hands. A mod whose grip gives another attack passes a function of the plain one. A mod whose grip raises the damage instead passes nothing and compares `TwoHandGrip.Reads` before and after the hit is worked out. `Gripping(character)` is the game's own answer.

`SnesStartingHands.Apply(harmony, when)` (FF6) lets a character keep a weapon in each hand when their own row starts them so: the SNES strikes with both hands whoever holds the weapons, while the game takes the first away without the Genji Glove's ability, and strikes with the right hand alone. Any other pair still needs the glove.

`HawkEyeRoll.Off(harmony, when)` (FF6) stops the game's roll for the Hawk-eye weapons (one Fight in two at x1.5, or x3 on a floating target), for a mod whose thrown weapons have another bonus. `DamageIncrementRules.LostHp` turns the game's Valiant Knife (1.2 times the lost HP, added last) into the SNES's (the lost HP, added first).

`SnesDice.Apply(harmony, on)` (FF6) rolls the Dice weapons as the SNES does: two dice from one random number, so 5 and 6 come up less often, and the face counted again only when three dice match (the game also does it for a pair). `Faces` holds the last roll for a mod whose damage for them differs.

### FF6 HP-based amounts

`SnesHpAmountCap.Apply(harmony, on, log)` keeps an attack or heal worth a unit's HP (functions 32-34: Pearl Wind, Exploder, Life) at 9999 at most, as on the SNES (or at the mod's own `HitLimit`). The native functions have no cap, so a monster with more HP than that could take or give all of it at once. It hooks `BaseValueFixedHPFunction.Calc`, before the `BattleCalcs` sites.

`SnesUndeadAbsorb.Apply(harmony, on, log)` lets a monster's heal on an undead monster that absorbs the heal's element heal it. The SNES flips heal and damage twice there. The game's `IsReverseRecovery` skips the undead flip between monsters, so only the absorb flip is left and the heal hurts. Heals cast by the party already get both.

### FF6 battle calculator policies

`BattleCalcs` composes mod policies on every battle result that starts as a number. A battle function's `Calc` sets the attacker, target, ability, and item on the calculator, then calls a site through `ICalcControllerProvider` and keeps the returned `ICalcResult`. The function's `UpdateParameter` applies that result to HP or MP later. The physical, magic, and recovery sites run `CalcExecuteFF6.PhysicalExecution` or `MagicExecution`, then `ExchangeValueForCondition`, then build the `CalcResult`. `RecoveryExection` only calls `MagicExecution`. The execution methods keep the number within ±9999. The sites have no direct callers, and none shares its code with another method.

| Site | Native method | Kind | `Argument` |
| --- | --- | --- | --- |
| `Fight` | `GetFightStatus` | physical | 0 |
| `Throw` | `GetThrowStatus`; a player's Throw of a weapon reaches `GetFightStatus` instead | physical | 0 |
| `Magic` | `GetMagicStatus` | magic | `standardValue`, which is 0 for spells because the ability carries the power |
| `FixedBaseMagic` | `GetFixedBaseValueMagicStatus(int)` | magic | base value |
| `Recovery` | `GetRecoveryStatus` | recovery | 0 |
| `FixedBaseRecovery` | `GetFixedBaseValueRecoveryStatus(int)` | recovery | base value |
| `FixedRecovery` | `GetFixedRecoveryStatus()` | recovery | 0 |
| `FixedRecoveryShare` | `GetFixedRecoveryStatus(int)` | recovery | denominator |
| `FixedResultRecovery` | `GetFixedResultValueRecoveryStatus(int)` | recovery | value |
| `Unique` | `GetUniqueStatus` | special | 0 |
| `HolyWater` | `GetHolyWaterValue` | special | 0 |
| `UniqueProvider` | `Serial.FF6.Calc.UniqueUpdateParameterProvider.HitCalc`, scoped by `BattleFunction23.HitCalc` | special | 0 |

The harness command `hits on` logs each result with what the game worked it out from: the attacker's level, attack, strength and magic, the weapon, the rows, the target's two defenses, and the game's value beside the final one. A test that finds a hit some percent off reads the reason there.

`UniqueUpdateParameterProvider.HitCalc` dispatches an ability's `process_prog` key, such as `GIL_THROW`, `FixedDamage`, or `LEVEL5`, to `HitCalc*` helpers. Some helpers keep a calculator site's result: GP Rain's damage is the result of `GetFixedBaseValueMagicStatus`. Others build the `CalcResult` themselves, sometimes after asking a site for a throwaway result: FLARE_STAR's helper gets a 0 Miss from `GetUniqueStatus` and builds its hit separately. The provider's `HitCalc` takes its result dictionaries by `ref`, and Il2CppInterop cannot patch it: Harmony's replacement throws `InvalidProgramException`. The kit hooks its only caller, `BattleFunction23.HitCalc()`, instead. It snapshots the function's result dictionary before the call. Afterwards it composes each entry that is new or changed, unless the entry is a result a nested site composed for that target, or a copy with the same value and hit type. For these results `Provider` is null, and `Act`, `Target`, and `UniqueKey` name the act, the unit hit, and the key.

One postfix per site at `Priority.First` runs the policy phases in this order:

1. **Base.** `RegisterBase` replaces the native value. The first answer in descending priority wins.
2. **Multipliers.** Every `RegisterMultiplier` factor joins one product. The kit applies it once to the base value and rounds half to even, so registration order does not change the value. Negative or non-finite factors are ignored.
3. **Override.** `RegisterOverride` returns a `CalcOverride`: the value after the multipliers, an optional hit type, and optional condition ids to add to the result, such as KO for an instant kill. The first answer in descending priority wins.
4. **Clamp.** The clamp runs only when a phase changed the value, the hit type, or the conditions. The first `RegisterClamp` answer gives the limits. Without one, a native value other than 0 that still lands (Hit, Critical, Recovery, MPHit, MPRecovery, HpAbs, or MpAbs) stays at least 1, and no value passes 9999.

`Observe` runs in a second postfix at `Priority.Last`, after every other postfix on the site. It reports the native value and hit type, the final value and hit type read from the result, the product of the multipliers, and the names of the winning base and override policies.

Policies receive the site and its kind, its argument, the native value and hit type, and the current value: the native value for base policies, the base value for multipliers, and the multiplied value for overrides and clamps. Return null to abstain. Equal priorities use registration order. A policy that throws abstains and logs once. When no phase changes the result, the kit writes nothing and the native result stands. A hook that fails to install makes the registration return false and leaves the native methods in place. Source-built copies share one installation through a subscription delegate that uses only BCL, Harmony, and game types.

A multiplier that reproduces an integer step returns `wanted / Value`. For example, a halving returns `max(1, Value / 2) / Value`. On its own it gives the integer result exactly. When several multipliers apply to one hit, the product is rounded once. The result can then differ by one from applying each integer step in turn.

Migrated callers:

| Mod | Policy | Phase | Sites |
| --- | --- | --- | --- |
| Kit | `SnesRelicPenalties` | multiplier | `Fight`, `Throw` |
| BNW | formulas | multiplier | physical, magic, and recovery kinds |
| BNW | Atma Weapon, back-row skills | multiplier | `Fight` |
| BNW | spread stars | multiplier | `Throw` (not reached: see below) |
| BNW | weapon effects (Cleave, undead slayers, criticals), X-Fight criticals | override | `Fight` |
| BNW | fractional healing items, Chakra MP | override | recovery kind |
| BNW | GP Rain and Chakra formulas | override | `Unique` (GP Rain's damage is not there: see below) |
| BNW | Mindblow | override | `Magic` |
| BNW | damage log, Kirin revive heal | observer | all, `Recovery` |
| WC | `-saw` Atma Weapon | multiplier | `Fight` |

`SnesRelicPenaltiesMod.OfferingWorn` and `GenjiWorn` say who gets those two penalties when a mod gives the relics' record bits to other items; without them the game's own accessory lists decide.

Two BNW rules kept the sites their old postfixes used, and in-game probes show that those sites do not carry the damage. A player's Throw of a Shuriken reaches `GetFightStatus`, so the spread-stars halving on `Throw` never applies. GP Rain's `GetUniqueStatus` result is a 0 Miss, and its damage comes from `GetFixedBaseValueMagicStatus`, so BNW's `GIL_THROW` formula never applies. Both were the same before the migration.

Other paths are owned elsewhere or are not a result value:

- **Derived results.** `AbsorptionFunction.CreateAttackCalc` gives the attacker a share of the composed target value. `BattleFunction13` splits party absorption, and `BattleFunctionMagicDuplation` and `BattleBasicFunction` copy results. They follow the composed value.
- **Inputs.** `ConfirmedMagic`, resistance tables, `CalcExecuteCorrection` getters such as accessories, Hawk Eye, and dice, `ExchangeValueForEquipment`, and the int base values from `BaseValueFixedHP*Function.Calc` change the native value before the base phase. The callers that set them keep them. BNW's Spirit and magic scoping prefixes are inputs of this kind.
- **Other owners.** `GetStealStatus` belongs to `SnesSteal`. `GetAddConditionStatus` and `GetRecoveryCondition` belong to `StatusChanges`; `SpellEffects` picks among the statuses of its own abilities there. Periodic damage and healing belong to `StatusTickHooks`.
- **Accuracy.** BNW turns a blinded thrower's GP Rain hit into a miss in a `BattleFunction23.HitCalc` postfix, after the observers. That rule decides whether the throw lands, not its value.
- **Not a number.** `GetFixedStatus(hitType)` returns value 0 with a hit type. The enemy summon functions `BattleFunction20` and `BattleFunction70` share a stub `HitCalc`.

### FF6 spell effects

A spell's SNES record names a routine of the battle code by its special effect byte. A mod that rewrote those routines describes them as data in its porter profile (`effect_routines`, over the list of vanilla's in `tools/snes_spell_effects.py`). The porter then builds each ability row from what the record does under those routines, and `plugin_rules` writes a rule for each ability that does something no function of the game's does. `SpellEffectRule.Parse` reads that list from the mod's plugin data, and `SpellEffects.Apply(harmony, rules, on, tag)` applies it. `SpellEffectRules.cs` documents the format and needs no game.

| Rule | Where it is applied |
| --- | --- |
| hits on random targets, only targets with a status, each target one time in n | A `BattleTargets` policy, once per act. Each of the act's functions gets the same units. Reflect's targets are kept, and an act that Runic took is left alone. |
| several hits | `BattleBasicFunction.HitCalc` and its overrides. The game's loop calculates each entry of the act's targets and adds up the entries of one unit, so the targets are repeated for that loop only. `GetCalcInfo` keeps the act's own number of targets for damage that is split. Attacks that each take a share of the HP left are added up on the result of one, afterwards. That needs two writes: `ICalcResultDic` holds the number shown, and the unit's HP loses `FunctionBase.calcResult` of the functions in `functionBases[unit]` (`GetCalcResult()` returns a copy of it). |
| amounts from steps, a level, or MP, or a set amount of MP; factors for the caster's HP, humans, a part | `BattleCalcs`: an override and a multiplier, with a clamp at the game's `MAX_HIT_VALUE`. `SpellEffects.SetsAmount(ability)` tells a mod's own damage steps to leave such an ability alone. |
| one status of several, statuses one time in n | `CalcControllerProvider.GetAddConditionStatus`. The result decides both what is shown and what is applied. |
| a theft one time in n | `BattleFunction52FF6.StealItem`. `SpellEffects.StealFailed` tells a mod's own steal rule. |
| strikes once | An ability the game repeats by its ID (`SpecialSwordActFunction`: Tempest and Flurry, each hit an act of its own) is taken out of that list. |

With the harness on, every act of such an ability writes `[spell effect]` lines: the targets picked, the amount with the game's own beside it, and each function's result with its statuses. `spelleffects` repeats the last ones.

`audit/ff6.py` has the offline check, `spell_effects(profile)`: it reads every ability row of a finished port back into the same words and compares them with the ROM's record.

### FF6 map transition requests

`MapTransitions.Register` receives the current map ID, incoming `LoadData`, and fade and BGM arguments at `EventProcedure.EventGotoMap`. The incoming data includes the destination, entrance point and view type. Return null to let the request continue, or supply a new `LoadData` and the two arguments. Treat the incoming data as read-only.

The first applicable policy in descending priority wins. Equal priorities use registration order. An optional preparation callback runs before the replacement is passed to the native handler. The native handler schedules the transition, and field readiness can be sampled later through `FieldMaps.Active`.
