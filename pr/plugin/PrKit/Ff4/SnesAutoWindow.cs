namespace PrKit.Ff4
{
    // The command menu can pass straight to another ready fighter without closing for a frame.
    // Only repeated updates for the same fighter belong to the same choice.
    internal struct SnesAutoWindow
    {
        const int Gap = 5;
        nint actor;
        int seen;

        public bool Take(nint fighter, int frame)
        {
            bool fresh = actor != fighter || frame - seen > Gap;
            actor = fighter;
            seen = frame;
            return fresh;
        }
    }
}
