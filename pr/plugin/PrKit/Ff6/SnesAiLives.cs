using System;

namespace PrKit.Ff6
{
    // Extra lives: a monster's counter script run as it runs at 0 HP, on copies of its state, once per life. Each
    // pass that brings the monster itself back (F5 mode 0 on its slot) without also ending it (F5 kill / die like
    // a boss on its slot, FB 0B 07) is one more life. The variables a pass changes carry into the next, which is
    // how scripts count their deaths. The random stream is fixed, so a display reads the same number every frame;
    // a restore that hangs on what hit it reads the last hit. Pure: the host hands it the battle (SnesAiHostLives).
    public static class SnesAiLives
    {
        public const int Max = 99;

        // lives left counting the one it is on (1: none extra); m and vars ($00-$23) are left as they were
        public static int Left(SnesAiMonster m, int self, ISnesAiBattle battle, byte[] vars)
        {
            if (m == null || m.CounterStart < 0 || self < 4 || self > 9) return 1;
            var sim = m.Copy();
            var v = (byte[])vars.Clone();
            var view = new LivesView(battle, self, v);
            int mask = 1 << (self - 4);
            for (int lives = 1; lives < Max; lives++)
            {
                bool back = false, ends = false;
                foreach (var a in SnesAi.RunCounter(sim, self, view, false))
                {
                    switch (a.Op)
                    {
                        case SnesAiOp.ChangeVar:
                            if (SnesAi.IsBattleVar(a.B1)) v[a.B1] = SnesAi.ChangeVar(v[a.B1], a.B2);
                            else sim.Var = SnesAi.ChangeVar(sim.Var, a.B2);
                            break;
                        case SnesAiOp.ChangeSwitch:
                            if (SnesAi.IsBattleVar(a.B2)) v[a.B2] = SnesAi.ChangeSwitch(v[a.B2], a.B1, a.B3);
                            else sim.Var = SnesAi.ChangeSwitch(sim.Var, a.B1, a.B3);
                            break;
                        case SnesAiOp.EntryExit when (a.B3 & mask) != 0:
                            if (a.B2 == 0) back = true;
                            else if (a.B2 == 1 || a.B2 == 5) ends = true;
                            break;
                        case SnesAiOp.Misc when a.B1 == 0x0B && a.B2 == 0x07:
                            ends = true;
                            break;
                    }
                }
                if (!back || ends) return lives;
            }
            return Max;
        }

        // the battle as the monster's script sees it at 0 HP, with the run-ahead's own variables and random stream
        sealed class LivesView : ISnesAiBattle
        {
            readonly ISnesAiBattle b;
            readonly int self;
            readonly byte[] vars;
            readonly Random rng = new Random(0x2E);
            public LivesView(ISnesAiBattle battle, int self, byte[] vars)
            {
                b = battle;
                this.self = self;
                this.vars = vars;
            }
            public int Rand(int n) => n <= 1 ? 0 : rng.Next(n);
            public int CharActor(int slot) => b.CharActor(slot);
            public bool MonsterPresent(int slot) => slot == self - 4 || b.MonsterPresent(slot);
            public int TargetableMask() => b.TargetableMask();
            public bool Dead(int unit) => unit != self && b.Dead(unit);
            public int Status(int unit, int word) => b.Status(unit, word);
            public int Hp(int unit) => unit == self ? 0 : b.Hp(unit);
            public int Mp(int unit) => b.Mp(unit);
            public int Level(int unit) => b.Level(unit);
            public int WeakElements(int unit) => b.WeakElements(unit);
            public bool CharPresentFlag(int slot) => b.CharPresentFlag(slot);
            public int BattleTimer() => b.BattleTimer();
            public int MonsterTimer(int unit) => b.MonsterTimer(unit);
            public int Formation() => b.Formation();
            public int CharsAlive() => b.CharsAlive();
            public int MonstersAlive() => b.MonstersAlive();
            public int MonsterTypesAlive() => b.MonsterTypesAlive();
            public int MonstersInBattleMask() => b.MonstersInBattleMask();
            public int MonstersAliveMask() => b.MonstersAliveMask();
            public bool GauRecruited() => b.GauRecruited();
            public byte BattleVar(int i) => vars[i];
            public int RetalTarget(int unit) => b.RetalTarget(unit);
            public int RetalCmdTarget(int unit) => b.RetalCmdTarget(unit);
            public int RetalCommand(int unit) => b.RetalCommand(unit);
            public int RetalAttack(int unit) => b.RetalAttack(unit);
            public int RetalItem(int unit) => b.RetalItem(unit);
            public int RetalElemTarget(int unit) => b.RetalElemTarget(unit);
            public int RetalElements(int unit) => b.RetalElements(unit);
            public int RetalFlags(int unit) => b.RetalFlags(unit);
            public int PrevAttacker(int unit) => b.PrevAttacker(unit);
            public int TargettingTarget(int unit) => -1;
            public void ClearTargettingTarget(int unit) { }
        }
    }
}
