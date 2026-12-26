# Working with the shared kit

- Keep the levels: shared -> game -> mod. The kit never names or imports a mod, and a shared part never uses a game's.
  Read [the three levels](pr/docs/layers.md), and run `python pr/tools/layer_check.py --base origin/main` before a pull request.
- For FF6 field events, follow the [event porting workflow](pr/MODDING.md#porting-a-field-event).
  Keep shared translation rules in the kit and each mod's story and room bindings in its own repository.
- Use the [headless testing guide](pr/docs/testing.md) to verify generated scenes in the intended story state.
