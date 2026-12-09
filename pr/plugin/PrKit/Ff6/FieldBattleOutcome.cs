namespace PrKit.Ff6
{
    // Field scripts can begin an encounter and consume its victory in the continuation.
    // Call RecordVictory from the battle reward callback. An escape gives no reward callback.
    public sealed class FieldBattleOutcome
    {
        int? expectedParty;
        bool won;

        public void Begin(int party)
        {
            expectedParty = party;
            won = false;
        }

        public void RecordVictory(int party)
        {
            if (expectedParty == party) won = true;
        }

        public bool TakeVictory(int party)
        {
            if (expectedParty != party) return false;
            bool result = won;
            expectedParty = null;
            won = false;
            return result;
        }
    }
}
