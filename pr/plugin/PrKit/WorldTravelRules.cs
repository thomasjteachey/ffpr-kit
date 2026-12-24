namespace PrKit
{
    // How much faster (or slower) than the game's own speed the party travels on the world map. Game-free: WorldTravel
    // applies it, PrKit.Tests checks it. 1 = the game's speed.
    public sealed class WorldTravelRules
    {
        // what the party moves by: the engine's own move states, in its order (FieldPlayerConstants.MoveState)
        public const int Walk = 0, Run = 1, Airship = 2, Ship = 3, LowFlying = 4, Chocobo = 5;

        public float FootRun = 1;        // on foot while running: the dash button and the Default Speed setting, as in a town
        public float Vehicle = 1;        // riding or flying
        public float VehicleSlow = 1;    // ... while the dash button is held
        public float AirshipSlow = 1;    // ... for the airship

        // autoRun: the player's Default Speed setting is Run; held: the dash button is down
        public float Factor(int moveState, bool held, bool autoRun)
        {
            switch (moveState)
            {
                case Walk: return held != autoRun ? FootRun : 1;
                case Airship: return held ? AirshipSlow : Vehicle;
                case Ship: case LowFlying: case Chocobo: return held ? VehicleSlow : Vehicle;
                default: return 1;       // the run state has its own speed; sliding floors and scripted speeds stay
            }
        }
    }
}
