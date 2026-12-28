#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;

namespace PrKit.Ff5
{
    // FF V's SNES battle arithmetic: one blow from one fighter to another, as the ROM's attack types work it out
    // (bank C2, 6408-91xx), on its own fighter records (128 bytes, the offsets below), in its own 8 and 16 bits: a
    // product keeps its low 16, a sum of two bytes may wrap. Game-free: SnesRulesFf5 fills the records from the game
    // and gives the answer back to it, and tools/romjudge/blow_ff5.py has every type judged by the ROM's own code.
    //
    // Not here, since they are the battle's and not a blow's: scanning, Void, Exit, Reset, Quick, the wall's hit
    // points, stealing, catching, controlling, songs, and what changes a formation (Knows says which types are).
    public sealed class SnesBlowFf5
    {
        // a fighter's record
        public const int Size = 128, Row = 0x00, Level = 0x02, Hp = 0x06, MaxHp = 0x08, Mp = 0x0A, MaxMp = 0x0C, RightShield = 0x11, LeftShield = 0x12,
            RightWeapon = 0x13, LeftWeapon = 0x14, Status1 = 0x1A, Status2 = 0x1B, Status3 = 0x1C, Status4 = 0x1D, CommandStatus = 0x1E, DamageMod = 0x1F,
            Passives1 = 0x20, Passives2 = 0x21, ElementUp = 0x22, Weight = 0x23, Strength = 0x28, Agility = 0x29, Vitality = 0x2A, Magic = 0x2B, Evade = 0x2C, Defense = 0x2D,
            MagicEvade = 0x2E, MagicDefense = 0x2F, Absorb = 0x30, Block = 0x31, Immune = 0x32, Half = 0x33, Weak = 0x34, Proof1 = 0x35, Proof2 = 0x36,
            Proof3 = 0x37, WeaponProperties = 0x38, ArmorProperties = 0x39, Attack1 = 0x44, Attack2 = 0x45, SwordElement1 = 0x50, SwordElement2 = 0x51,
            SwordElement3 = 0x52, SwordStatus1 = 0x53, SwordStatus2 = 0x54, SwordSpecial = 0x55, ActionFlag = 0x56, Command = 0x57, Multiplier = 0x62,
            CantEvade = 0x64, Kind = 0x65, Specialty = 0x6E, Always1 = 0x70, Always2 = 0x71, Always3 = 0x72, Always4 = 0x73, BonusStrength = 0x74,
            BonusAgility = 0x75, BonusMagic = 0x77, BonusLevel = 0x78, SwordLook = 0x7A;
        public const int Undead = 0x01, Heavy = 0x20, Human = 0x80;                                    // Kind
        public const int Blind = 0x01, Zombie = 0x02, Poison = 0x04, Float = 0x08, Mini = 0x10, Toad = 0x20, Stone = 0x40, Dead = 0x80;     // Status1
        public const int Images = 0x03, Mute = 0x04, Berserk = 0x08, Charm = 0x10, Paralyze = 0x20, Sleep = 0x40, Old = 0x80;               // Status2
        public const int Regen = 0x01, Invulnerable = 0x02, Slow = 0x04, Haste = 0x08, Stop = 0x10, Shell = 0x20, Protect = 0x40, Reflect = 0x80;     // Status3
        public const int Hidden = 0x01, Critical = 0x02, Singing = 0x04, Leak = 0x08, Countdown = 0x10, Controlled = 0x20, FalseImage = 0x40;         // Status4
        public const int BySword = 1, ByKnife = 2, ByCape = 3, ByGrasp = 5, ByShield = 6, ByAegis = 7; // what a blow was stopped by
        public const int None = -1, Most = 9999, Monsters = 4;                                         // (places 0-3 are the party's)

        // the rolls: a number from low to high, both in reach; one from 0 to 99
        public interface IDice { int Range(int low, int high); int Percent(); }

        // --- asked ------------------------------------------------------------------------------------------------------
        public byte[] By, On;                         // the two records (one array for a blow at oneself); both may be changed
        public byte[] First;                          // the record of the party's first place (the ROM looks there by mistake: States)
        public int ByPlace, OnPlace;
        public int Type, P1, P2, P3;                  // the attack type and its three numbers
        public int Targetting, Category, Power;       // of the attack or weapon record; Power: a weapon's
        public int Targets = 1;                       // how many the attack was aimed at; 0 for Fight, which never says (and any but 1 halves)
        public int Escapes, CurrentHp;                // CurrentHp: what White Wind heals (the caster's as the turn began)
        public int ThrownPower;
        public long Gil;
        public bool Void, OnIsHere = true, OnComesBack = true;     // OnIsHere: alive and in the battle; OnComesBack: a monster that can be revived
        public bool Walled;                           // the party's Earth Wall stands: a monster's named blow leaves no state
        public bool FirstDrink = true;                // nobody doubled this one's HP yet

        // --- answered ---------------------------------------------------------------------------------------------------
        public int Base, OwnLoss, Damage, OwnHeal, Heal, OwnMpHeal, MpHeal, OwnMpLoss, MpDamage;       // None: not said
        public int Missed;                            // 0: it hit; 0x80 and up: a miss that shows (a weapon's)
        public int StoppedBy, Duration, PartyHeal, GilSpent;
        public int HitChance, EvadeChance;            // of the last roll, None without one
        public bool NoEffect, Crit, OnDied, AnotherElement;        // NoEffect: an element it is immune to (a 0, not a miss)

        IDice dice;
        int attack, m, defense, element, level, strength, agility, magic;
        bool healed, sword;

        static readonly bool[] known = Types();
        public static bool Knows(int type) => known[type & 0x7F];

        static bool[] Types()
        {
            var all = new bool[128];
            for (int i = 1; i <= 0x75; i++) all[i] = true;
            foreach (int no in new[] { 0x1D, 0x1E, 0x1F, 0x20, 0x21, 0x22, 0x23, 0x43, 0x44, 0x48, 0x5B, 0x5E, 0x60, 0x61, 0x62, 0x65, 0x66, 0x67, 0x68, 0x69, 0x6A, 0x71 })
                all[no] = false;
            return all;
        }

        public void Strike(IDice with)
        {
            dice = with;
            Base = OwnLoss = Damage = OwnHeal = Heal = OwnMpHeal = MpHeal = OwnMpLoss = MpDamage = HitChance = EvadeChance = None;
            Missed = StoppedBy = Duration = PartyHeal = GilSpent = attack = m = defense = element = 0;
            NoEffect = Crit = OnDied = healed = sword = false;
            Stats(By);
            // nothing touches what is invulnerable or a false image
            if (Has(On, Status3, Always3, Invulnerable) || Has(On, Status4, Always4, FalseImage)) return;
            var by = By;
            Attack(Type & 0x7F);
            By = by;
        }

        // --- the records -----------------------------------------------------------------------------------------------
        static int Word(byte[] f, int at) => f[at] | f[at + 1] << 8;
        static void Word(byte[] f, int at, int v) { f[at] = (byte)v; f[at + 1] = (byte)(v >> 8); }
        static bool Has(byte[] f, int status, int always, int bits) => ((f[status] | f[always]) & bits) != 0;
        public static bool IsUndead(byte[] f) => (f[Kind] & Undead) != 0 || (f[ArmorProperties] & 0x02) != 0;
        static bool IsHeavy(byte[] f) => (f[Kind] & Heavy) != 0;
        bool OnMonster => OnPlace >= Monsters;
        bool ByMonster => ByPlace >= Monsters;
        bool Miss { get => Missed != 0; }
        void Misses() => Missed++;
        void Shows() => Missed = 0x80;                // a weapon's miss

        void Stats(byte[] f)
        {
            int With(int at, int bonus) => Math.Min(f[at] + f[bonus] & 0xFF, 99);
            strength = With(Strength, BonusStrength); agility = With(Agility, BonusAgility); magic = With(Magic, BonusMagic); level = With(Level, BonusLevel);
        }

        // --- hitting ---------------------------------------------------------------------------------------------------
        void Chances(int hit, int evade) { HitChance = hit & 0xFF; EvadeChance = evade & 0xFF; }

        void ByLevel()
        {
            int d = (P1 + level & 0xFF) - (On[Level] + On[BonusLevel] & 0xFF);
            Chances(d < 0 ? 1 : Math.Min(d, 99), On[MagicEvade]);
        }

        // asleep, charmed, paralyzed or stopped: it cannot ward anything off
        bool Helpless() => Has(On, Status2, Always2, 0x70) || (On[Status3] & Stop) != 0;

        void Aegis()
        {
            if (Helpless() || (On[ArmorProperties] & 0x80) == 0 || dice.Percent() >= 33 || ByPlace == OnPlace) return;
            StoppedBy = ByAegis;
            Misses();
        }

        void WardedOff()
        {
            if (Helpless()) return;
            foreach (var (at, bit, under, by) in new[] { (Passives1, 0x40, 25, ByGrasp), (WeaponProperties, 0x80, 25, BySword), (WeaponProperties, 0x40, 25, ByKnife), (ArmorProperties, 0x40, 33, ByCape) })
            {
                if ((On[at] & bit) == 0 || dice.Percent() >= under || ByPlace == OnPlace) continue;
                StoppedBy = by;
                Misses();
                return;
            }
        }

        void ManyTargetsHit()
        {
            if ((Targetting & 0x40) == 0 && Targets != 1) HitChance = Math.Max(HitChance >> 1, 1);
        }

        void ShellHit()
        {
            if (Has(On, Status3, Always3, Shell)) HitChance = Math.Max(HitChance >> 1, 1);
            if (Has(On, Status1, Always1, Toad)) EvadeChance = 0;
        }

        void SizeHit()
        {
            if (Has(On, Status1, Always1, Toad)) EvadeChance = 0;
            if (Has(On, Status1, Always1, Mini)) EvadeChance = Math.Min(EvadeChance << 1 & 0xFF, 99);
        }

        void Roll()
        {
            if (dice.Percent() >= HitChance || dice.Percent() < EvadeChance) Misses();
        }

        void RollBlow()
        {
            if (dice.Percent() >= HitChance) { Misses(); return; }
            if (Helpless() || dice.Percent() >= EvadeChance) return;
            if ((On[RightShield] | On[LeftShield]) != 0)
            {
                if (ByPlace == OnPlace) return;
                StoppedBy = ByShield;
            }
            Misses();
        }

        void AnImage()
        {
            if ((On[Status2] & Images) == 0) return;
            On[Status2]--;
            Misses();
        }

        bool Unavoidable => (Category & On[CantEvade]) != 0;

        // a weapon's hit
        void HitBlow()
        {
            if (!Has(On, Status2, Always2, 0x70) && (By[DamageMod] & 0x80) == 0 && !Unavoidable)
            {
                WardedOff();
                if (Miss) return;
                SizeHit();
                if (Has(By, Status1, Always1, Blind)) HitChance >>= 2;
                RollBlow();
                if (Miss) return;
            }
            AnImage();
        }

        void HitSpell()
        {
            if ((P1 & 0x80) != 0 || Unavoidable) return;
            ByLevel();
            Aegis();
            if (Miss) return;
            ManyTargetsHit();
            ShellHit();
            Roll();
        }

        // ... that never misses a friend, or a monster
        void HitSpellUnlessFoe()
        {
            if ((P1 & 0x80) != 0) return;
            if ((P2 & 0x80) != 0 && (!ByMonster && !OnMonster || OnMonster)) return;
            HitSpell();
        }

        void HitBodySpell()
        {
            if ((P1 & 0x80) != 0) return;
            Chances(P1, On[Evade]);
            WardedOff();
            if (Miss) return;
            SizeHit();
            RollBlow();
        }

        // --- what a blow is worth: Attack, M and Defense -----------------------------------------------------------------
        static int W(int v) => v & 0xFFFF;
        int Of(int stat, int per) => level * stat / per;

        void Spell(int part, int against) { attack = P2 + dice.Range(0, P2 / part); m = Of(magic, 256) + 4; defense = against; }
        void NormalSpell() => Spell(8, On[MagicDefense]);
        void Flare() => Spell(32, On[MagicDefense] / 32);
        void BodySpell() => Spell(8, On[Defense]);
        void RandomSpell() { attack = dice.Range(0, 150) + 50; m = P2; defense = On[MagicDefense]; }
        void LevelSpell() { attack = dice.Range(0, 90) + 10; m = level / 8 + 2; defense = On[MagicDefense]; }

        void SwordBlow() { attack = Power + dice.Range(0, Power / 8); m = Of(strength, 128) + 2; defense = On[Defense]; }
        void KnifeBlow() { attack = Power + dice.Range(0, 3) & 0xFF; m = Of(strength, 128) + 2 + ((level * agility & 0xFF) >> 7); defense = On[Defense]; }     // (agility: the low byte, a bug)
        void AxeBlow() { attack = (Power >> 1) + dice.Range(0, Power); m = Of(strength, 128) + 2; defense = On[Defense] / 4; }
        void BellBlow() { int half = Power >> 1; attack = half + dice.Range(0, half); m = Of(agility, 128) + 2 + Of(magic, 128); defense = On[MagicDefense]; }
        void RodBlow() { attack = dice.Range(0, Power) * 2; m = Of(magic, 256) + 2; defense = On[MagicDefense]; }

        void FistBlow()
        {
            attack = Power + dice.Range(0, level / 4);
            m = 2;
            defense = On[Defense];
            if ((By[Passives2] & 0x40) == 0) return;      // Brawl
            attack += level * 2;
            m = Of(strength, 256) + 2;
            if ((By[ArmorProperties] & 0x20) != 0) attack += 50;
        }

        void MonsterBlow()
        {
            int own = By[Attack1];
            attack = own + dice.Range(0, own / 8);
            m = By[Multiplier];
            defense = On[Defense];
        }

        void StrongBlow()
        {
            int own = By[Attack1];
            attack = own * 8;
            m = By[Multiplier];
            attack += dice.Range(0, own / 8);
            defense = On[Defense];
        }

        void Paired(int power) { attack = power; m = Of(strength, 128) + Of(agility, 128) + 2; defense = On[Defense]; }
        void ThrownBlow() => Paired(ThrownPower + dice.Range(0, ThrownPower / 8));
        void ChickenBlow() => Paired(Escapes >> 1);
        void BraveBlow() { attack = Math.Max(Power - Escapes, 0); m = Of(strength, 128) + 2; defense = On[Defense]; }
        void StrengthSpell() { attack = P2 + dice.Range(0, P2); m = Of(strength, 128) + 1; defense = On[Defense]; }
        void GoblinBlow() { attack = By[Attack1] + By[Attack2]; m = ByMonster ? By[Multiplier] : Of(strength, 128) + 2; defense = On[Defense]; }
        void OfAnItem() { attack = P1; m = P2; defense = 0; }

        void GilBlow()
        {
            attack = level + 10;
            int cost = P1 * level;
            if (Gil < cost) attack = 0; else GilSpent = cost;
            m = P2;
            defense = On[Defense];
        }

        // --- what changes it -------------------------------------------------------------------------------------------
        void ManyTargets() { if ((Targetting & 0x40) == 0 && Targets != 1) attack >>= 1; }

        void Rows()
        {
            if ((By[CommandStatus] & 0x10) != 0) return;         // from the air
            if ((By[Row] & 0x80) != 0) m >>= 1;
            if ((On[Row] & 0x80) != 0) m >>= 1;
        }

        void FromTheAir() { if ((By[CommandStatus] & 0x10) != 0) m = W(m << 1); else Rows(); }

        void CommandChanges()
        {
            int how = By[DamageMod];
            if ((how & 0x40) != 0) attack = W(attack << 1);
            if ((how & 0x20) != 0) attack >>= 1;
            if ((how & 0x10) != 0) m = W(m << 1);
            if ((how & 0x08) != 0) m >>= 1;
            if ((how & 0x04) != 0) defense = 0;
            if ((On[Kind] & Human) != 0 && (how & 0x01) != 0) attack = W(attack << 1);
            if ((On[CommandStatus] & 0x80) != 0) m >>= 1;        // defending
            if ((On[CommandStatus] & 0x40) != 0) attack = 0;     // guarding
        }

        void TwoHands()
        {
            if ((By[Passives2] & 0x20) != 0 && (By[RightShield] | By[LeftShield]) == 0 && (By[RightWeapon] == 0 || By[LeftWeapon] == 0)) m = W(m << 1);
        }

        void ShellAndToad()
        {
            if (Has(On, Status3, Always3, Shell)) m >>= 1;
            if (Has(On, Status1, Always1, Toad)) defense = 0;
        }

        // (the ROM's slip, twice: having cleared or set a number for a toad or a mini, it reads the next state from the party's
        // first fighter, the second time three bytes too far)
        void ProtectAndSize()
        {
            bool small = Has(On, Status1, Always1, Toad | Mini);
            if (small) defense = 0;
            if (Has(small ? First ?? On : On, Status3, Always3, Protect)) m >>= 1;
        }

        void OwnState()
        {
            bool small = Has(By, Status1, Always1, Toad | Mini);
            if (small) attack = 3;
            if (small ? First != null && Has(First, Status2 + 3, Always2 + 3, Berserk) : Has(By, Status2, Always2, Berserk)) attack = W(W(attack << 1) + attack) >> 1;
        }

        void Blow(bool rows = true) { if (rows) Rows(); CommandChanges(); }
        void States() { ProtectAndSize(); OwnState(); }

        void Runes()
        {
            int have = Word(By, Mp);
            if (have < P3) return;
            Word(By, Mp, have - P3);
            attack += P2;
            m += Of(magic, 128);
            Crit = true;
        }

        void Raised() { if ((By[ElementUp] & element) != 0) attack = W((attack >> 1) + attack); }

        // the elements of a magic sword
        void SwordMagic()
        {
            element = By[SwordElement1] | By[SwordElement2] | By[SwordElement3];
            if ((element | By[SwordStatus1] | By[SwordStatus2] | By[SwordSpecial]) != 0) sword = true;
            if ((By[SwordSpecial] & 0x80) != 0) { attack = W(attack + 100); defense >>= 2; }
            else if ((On[Absorb] & element) != 0) { healed = true; defense = 0; }
            else if ((On[Immune] & element) != 0) Misses();
            else if ((On[Half] & element) != 0) m >>= 1;
            else if ((On[Weak] & By[SwordElement3]) != 0)
            {
                if (IsHeavy(On)) { attack = W(attack << 2); defense = 0; }
                else if ((On[Status1] & Zombie) == 0) { On[Status1] |= Dead; OnDied = true; }
            }
            else if ((On[Weak] & By[SwordElement2]) != 0) { attack = W(W(attack << 1) + attack); defense = 0; }
            else if ((On[Weak] & By[SwordElement1]) != 0) { attack = W(attack << 1); defense = 0; }
        }

        void Elements(int of, bool spell)
        {
            element = of;
            if (spell) Raised();
            if (sword) return;
            if ((On[Absorb] & element) != 0) { healed = true; defense = 0; }
            else if (spell && (On[Block] & element) != 0) Misses();
            else if ((On[Immune] & element) != 0) { Misses(); if (spell) NoEffect = true; }
            else if ((On[Half] & element) != 0) attack >>= 1;
            else if ((On[Weak] & element) != 0) { attack = W(attack << 1); defense = 0; }
        }

        // ... of what takes a part of somebody's HP
        void PartElements()
        {
            element = P1;
            if ((On[Absorb] & element) != 0) healed = true;
            else if ((On[Immune] & element) != 0) Misses();
            else if ((On[Half] & element) != 0) P2 >>= 1;
            else if ((On[Weak] & element) != 0) P2 = P2 << 1 & 0xFF;
        }

        void CritRoll(int chance)
        {
            if (sword || dice.Percent() >= chance) return;
            Crit = true;
            attack = W(attack << 1);
            defense = 0;
        }

        void CritByKind()
        {
            if ((On[Kind] & P1) == 0) return;
            Crit = true;
            m = W(m << 1);
            defense = 0;
        }

        // --- the numbers -----------------------------------------------------------------------------------------------
        void Count() => Base = attack <= defense ? 0 : Math.Min(W((attack - defense) * Math.Max(m, 1)), Most);

        void Lands()
        {
            Count();
            if (Base != 0 && healed) Heal = Base; else Damage = Base;
        }

        // ... of a blow that may carry a magic sword
        void LandsWithSword()
        {
            Count();
            if (Base == 0) { Damage = 0; return; }
            if (Unavoidable) m = W(m << 1);           // (only a draining sword counts again)
            if ((By[SwordSpecial] & 0x40) != 0) Drains();
            else if ((By[SwordSpecial] & 0x20) != 0)
            {
                int quarter = Word(IsUndead(On) ? By : On, Mp) >> 2;
                if (IsUndead(On)) MpHeal = OwnMpLoss = quarter; else OwnMpHeal = MpDamage = quarter;
            }
            else if (healed) Heal = Base;
            else Damage = Base;
        }

        void Drains()
        {
            Count();
            if (IsUndead(On)) OwnLoss = Heal = Base; else Damage = OwnHeal = Base;
        }

        void DrainsMp()
        {
            int n = W(W(attack - defense) * m);
            if (IsUndead(On)) MpHeal = OwnMpLoss = Math.Min(n, Word(By, Mp)); else OwnMpHeal = MpDamage = Math.Min(n, Word(On, Mp));
        }

        void GivesMp() => MpHeal = W(W(attack - defense) * m);
        void Cures() { if (IsUndead(On)) { LandsWithSword(); return; } Count(); Heal = Base; }
        static void FillHp(byte[] f) => Word(f, Hp, Word(f, MaxHp));
        static void FillMp(byte[] f) => Word(f, Mp, Word(f, MaxMp));
        void CuresAll() { if (IsUndead(On)) ToCritical(); else FillHp(On); }

        void ToCritical()
        {
            if (IsHeavy(On)) { Misses(); return; }
            int left = dice.Range(0, 8) + 1;
            if (left < Word(On, Hp)) Word(On, Hp, left);
        }

        void Gravity() => Base = Damage = IsHeavy(On) ? 0 : Math.Min((Word(On, Hp) * P2) >> 4, Most);
        static int Sixteenths(int of, int n) => Math.Max(Math.Min((of * n) >> 4, Most), 1);

        // --- states ----------------------------------------------------------------------------------------------------
        void LastsFor()
        {
            int n = Math.Min((P2 & 0x7F) * 2 + level / 4, 0xFF);
            if ((P2 & 0x80) == 0) n = IsHeavy(On) ? 30 : Math.Max(n - (On[Level] + On[BonusLevel] & 0xFF) / 4, 1);
            Duration = n;
        }

        // a state that wears off starts its clock, and the ROM forgets whose blow it is: from here on the target's own record
        // is read for the attacker's (StartTimer), so a named blow that poisons goes on with the target's named blow
        void Clock(int bits, int timed) { if ((bits & timed) != 0) { By = On; Stats(On); } }

        // whoever it is loses the turn they were waiting for (and the ROM's own numbers become theirs: ResetATB)
        void LosesTurn() { Stats(On); On[ActionFlag] = 0x80; On[Command] = 0; }

        void Puts1(int bits, bool anyway = false)
        {
            if (!anyway)
            {
                if ((On[Proof1] & bits) != 0) { Misses(); return; }
                if (!OnMonster && (bits & Zombie) != 0)
                {
                    if (Has(On, Status1, Always1, Stone | Zombie)) { Misses(); return; }
                    LosesTurn();
                    Word(On, Hp, 0);
                }
                else if (OnMonster && (bits & Stone) != 0) { On[Status1] |= Dead; return; }        // a monster dies of it
                if ((On[Status1] & Zombie) != 0) { Misses(); return; }
            }
            On[Status1] |= (byte)bits;
            Clock(bits, Poison);
        }

        void Puts2(int bits, bool anyway = false)
        {
            if (!anyway && (On[Proof2] & bits) != 0) { Misses(); return; }
            bool turned = false;
            if ((bits & (Charm | Berserk)) != 0)
            {
                if (Has(On, Status2, Always2, Charm | Berserk) || (On[Status4] & Controlled) != 0) { Misses(); return; }
                if (!OnMonster) { LosesTurn(); turned = true; }
            }
            if (!turned && (bits & Paralyze) != 0 && Has(On, Status2, Always2, Paralyze)) { Misses(); return; }
            On[Status2] |= (byte)bits;
            Clock(bits, Old | Paralyze | Mute);
        }

        void Puts3(int bits, bool anyway = false)
        {
            if (!anyway && ((On[Proof3] & bits) != 0 || (bits & Stop) != 0 && Has(On, Status2, Always2, Charm))) { Misses(); return; }
            On[Status3] |= (byte)bits;
            Clock(bits, Reflect | Stop | Regen);
        }

        void Puts4(int bits)
        {
            if ((bits & Countdown) != 0 && Has(On, Status4, Always4, bits)) { Misses(); return; }
            On[Status4] |= (byte)bits;
            Clock(bits, Leak | Countdown);
        }

        void Leaks(int time) { Duration = time; Puts4(Leak); }

        // Haste, Slow and the like: keep `kept` of what it has, add `bits`
        void Puts3Alone(int kept, int bits)
        {
            if ((On[Proof3] & bits) != 0) { Misses(); return; }
            On[Status3] = (byte)(On[Status3] & kept | bits);
        }

        void SwordStates()
        {
            Puts1(By[SwordStatus1]);
            Puts2(By[SwordStatus2]);
            Missed = 0;
        }

        void MaybeState(int chance, int bits)
        {
            if (sword || dice.Percent() >= (chance & 0x7F)) return;
            if ((chance & 0x80) != 0) { Puts1(bits); if ((On[Status1] & Dead) != 0) OnDied = true; } else Puts2(bits);
            Missed = 0;
        }

        void SpecialtyStates()
        {
            int s = By[Specialty];
            Puts1(((s & 0x20) != 0 ? Poison : 0) | ((s & 0x10) != 0 ? Blind : 0));
            s = By[Specialty];
            Puts2(((s & 0x40) != 0 ? Old : 0) | ((s & 0x08) != 0 ? Paralyze : 0) | ((s & 0x04) != 0 && (On[Status4] & Controlled) == 0 ? Charm : 0));
            s = By[Specialty];
            if ((s & 0x02) != 0) Puts4(Leak);
            Missed = 0;
        }

        void Kills()
        {
            if (IsHeavy(On)) { Misses(); return; }
            HitSpellUnlessFoe();
            if (Miss) return;
            if ((On[Status1] & Zombie) != 0) Misses(); else On[Status1] |= Dead;
        }

        void Revives()
        {
            if (OnMonster && !OnComesBack || (On[Status1] & Zombie) != 0) { Misses(); return; }
            On[Status1] &= 0x7F;
            Word(On, Hp, Math.Min(Word(On, Hp) + Sixteenths(Word(On, MaxHp), P3), Word(On, MaxHp)));
        }

        void Clears(int at, int kept) => On[at] &= (byte)kept;

        static void Add(byte[] f, int at, int n) => f[at] = (byte)Math.Min(f[at] + n, 0xFF);
        static void Halve(byte[] f, int at) => f[at] = (byte)Math.Max(f[at] >> 1, 1);

        void Drinks()
        {
            if (OnMonster || !FirstDrink) { Misses(); return; }
            Word(On, MaxHp, Math.Min(W(Word(On, MaxHp) << 1), Most));
            Word(On, Hp, Math.Min(W(Word(On, Hp) << 1), Most));
        }

        void AtLevel() { if (P1 == 0 || On[Level] % P1 != 0) Misses(); }

        void GrandCross()
        {
            if ((On[Status1] & (Dead | Stone | Zombie)) != 0) return;
            int n = dice.Range(0, 17);
            if (n < 7) Puts1(new[] { Dead, Stone, Toad, Mini, Poison, Zombie, Blind }[n]);
            else if (n < 13) Puts2(new[] { Old, Sleep, Paralyze, Charm, Berserk, Mute }[n - 7]);
            else if (n < 15) Puts3(Slow);
            else if (n < 17) Puts4(n == 15 ? Countdown : Leak);
            else ToCritical();
            Missed = 0;
        }

        // --- the attack types ------------------------------------------------------------------------------------------
        void Forgive() { if (NoEffect) Missed = 0; }         // (an immune target: a 0 shows)

        void SpellLands(int of, bool raised = true)
        {
            ManyTargets();
            ShellAndToad();
            Elements(of, true);
            if (!Miss) Lands();
        }

        void SwordLands(int of)
        {
            SwordMagic();
            if (OnDied) return;
            if (!Miss && of >= 0) Elements(of, false);
            if (Miss) { Shows(); return; }
            LandsWithSword();
            SwordStates();
        }

        // a weapon's hit: false when it missed
        bool Hits(int hit, int evade)
        {
            Chances(hit, evade);
            HitBlow();
            if (Miss) Shows();
            return !Miss;
        }

        void Attack(int type)
        {
            switch (type)
            {
                case 0x01:                            // a monster's Fight
                    if (!Hits(100, On[Evade])) return;
                    MonsterBlow(); Blow(); States(); SwordMagic();
                    if (Miss) Shows(); else LandsWithSword();
                    return;
                case 0x02:                            // ... and its named blow
                    if ((By[Specialty] & 0x80) == 0 && !Hits(100, On[Evade])) return;
                    AnImage();
                    if (Miss) { Shows(); return; }
                    MonsterBlow(); Blow(); States();
                    if ((By[Specialty] & 0x80) != 0) defense = 0;
                    if ((By[Specialty] & 0x01) != 0) attack = W((attack >> 1) + attack);
                    SwordMagic();
                    if (Miss) { Shows(); return; }
                    LandsWithSword();
                    if (OnMonster || !Walled) SpecialtyStates();
                    return;
                case 0x03: case 0x04: case 0x05:      // magic swords
                    Array.Clear(On, SwordElement1, 6);
                    On[SwordLook] = (byte)P1;
                    On[SwordElement1 + type - 3] = (byte)P2;
                    On[SwordStatus1 + type - 3] = (byte)P3;
                    return;
                case 0x06: Aegis(); if (!Miss) { NormalSpell(); SpellLands(P3); } Forgive(); return;
                case 0x07:                            // a part of its HP
                    HitSpellUnlessFoe();
                    if (Miss) return;
                    if (IsHeavy(On)) { Misses(); return; }
                    Gravity();
                    P2 = 60; LastsFor(); Puts2(P3);
                    Missed = 0;
                    return;
                case 0x08: Flare(); SpellLands(P3); Forgive(); return;
                case 0x09: RandomSpell(); SpellLands(P3); Forgive(); return;
                case 0x0A:
                    HitBodySpell();
                    if (!Miss) { BodySpell(); ProtectAndSize(); Elements(P3, true); if (!Miss) Lands(); }
                    Forgive();
                    return;
                case 0x0B:
                    Aegis();
                    if (!Miss) { LevelSpell(); SpellLands(P1); if (!Miss) MaybeState(P2, P3); }
                    Forgive();
                    return;
                case 0x0C:
                    Aegis();
                    if (!Miss) { Flare(); SpellLands(P1); if (!Miss) Leaks(P3); }
                    Forgive();
                    return;
                case 0x0D:
                    if ((By[DamageMod] & 0x80) == 0) HitSpellUnlessFoe();
                    if (Miss) { if (!ByMonster && (By[ActionFlag] & 0x80) != 0) Shows(); return; }
                    NormalSpell(); ShellAndToad(); Drains();
                    return;
                case 0x0E: HitSpellUnlessFoe(); if (!Miss) { Flare(); ShellAndToad(); DrainsMp(); } return;
                case 0x0F: HitSpellUnlessFoe(); if (!Miss) ToCritical(); return;
                case 0x10: NormalSpell(); defense = 0; ManyTargets(); Cures(); return;
                case 0x11: NormalSpell(); defense = 0; if (Targets != 1) { ManyTargets(); Cures(); } else CuresAll(); return;
                case 0x12: HitSpell(); if (!Miss) Puts1(P3); return;
                case 0x13: HitSpell(); if (!Miss) { LastsFor(); Puts2(P3); } return;
                case 0x14: HitSpell(); if (!Miss) { LastsFor(); Puts3(P3); } return;
                case 0x15: HitSpellUnlessFoe(); if (!Miss) { if ((On[Proof1] & P3) != 0) Misses(); else On[Status1] ^= (byte)P3; } return;
                case 0x16: HitSpell(); if (!Miss) Puts3Alone(P2, P3); return;
                case 0x17:
                    if (IsUndead(On)) { FillHp(On); return; }
                    HitSpellUnlessFoe();
                    if (!Miss) { if (OnIsHere) Puts1(P3); else Misses(); }
                    return;
                case 0x18: Kills(); return;
                case 0x19:
                    if ((By[Status2] & Charm) != 0) { Misses(); return; }
                    Clears(Status3, P3); Clears(Status2, P2); Clears(Status1, P1);
                    return;
                case 0x1A:
                    if (IsUndead(On)) { Kills(); return; }
                    if ((On[Status1] & Dead) == 0) { Misses(); return; }
                    Revives();
                    if ((P2 & 0x80) != 0) FillMp(On);
                    return;
                case 0x1B: NormalSpell(); ShellAndToad(); Lands(); PartyHeal = Damage >> 2; return;
                case 0x1C: On[Absorb] |= (byte)P1; On[Immune] |= (byte)P2; On[Weak] |= (byte)P3; return;
                case 0x24: OfAnItem(); Medicine(); Cures(); return;
                case 0x25: OfAnItem(); Medicine(); GivesMp(); return;
                case 0x26:
                    if ((P1 & 0x80) != 0) CuresAll();
                    if ((P1 & 0x40) != 0) FillMp(On);
                    if ((P1 & 0x20) != 0)
                    {
                        Word(On, Hp, Math.Min(Word(On, Hp) + (Word(On, MaxHp) >> 1), Word(On, MaxHp)));
                        Word(On, Mp, Math.Min(Word(On, Mp) + (Word(On, MaxMp) >> 1), Word(On, MaxMp)));
                    }
                    return;
                case 0x27: Duration = 90; Puts3(P3, true); Puts2(P2, true); Puts1(P1, true); return;
                case 0x28: HitSpell(); if (!Miss) Damage = Math.Min(P2 | P3 << 8, Most); return;
                case 0x29:
                    if (IsHeavy(On)) { Misses(); return; }
                    HitSpell();
                    if (!Miss) { Duration = P2; Puts4(P3); }
                    return;
                case 0x2A:
                    PartElements();
                    if (Miss) return;
                    Part(Word(On, MaxHp));
                    if (P3 != 0) Leaks(P3);
                    return;
                case 0x2B:
                    PartElements();
                    if (Miss) return;
                    Part(Word(By, Hp));
                    By[Status1] |= (byte)P3;
                    return;
                case 0x2C: if (dice.Percent() < 50) Puts1(P1); else { LastsFor(); Puts2(P3); } return;
                case 0x2D:
                    if (Has(On, Status1, Always1, Float)) Misses();
                    else { NormalSpell(); SpellLands(P3); }
                    Forgive();
                    return;
                case 0x2E:
                    HitBodySpell();
                    if (Miss) return;
                    BodySpell(); ProtectAndSize(); Lands(); Puts1(P3);
                    Missed = 0;
                    return;
                case 0x2F: if ((On[Kind] & P1) == 0) Misses(); else Puts1(P3); return;
                case 0x30: if (!Hits(100, On[Evade])) return; FistBlow(); Blow(); States(); CritRoll(P1); Lands(); return;
                case 0x31: if (!Hits(100, On[Evade])) return; SwordBlow(); Blow(); TwoHands(); States(); SwordLands(P1); return;
                case 0x32: if (!Hits(100, On[Evade] >> 1)) return; KnifeBlow(); Blow(); States(); SwordLands(P1); return;
                case 0x33: if (!Hits(100, On[Evade])) return; SwordBlow(); CommandChanges(); FromTheAir(); States(); BlowElement(P1); return;
                case 0x34: if (!Hits(P1, On[Evade])) return; AxeBlow(); Blow(); TwoHands(); States(); Lands(); return;
                case 0x35: if (!Hits(P1, On[Evade] >> 1)) return; KnifeBlow(); Blow(false); States(); Lands(); MaybeState(P2, P3); return;
                case 0x36:
                    if (!Hits(P1, On[Evade] >> 1)) return;
                    KnifeBlow(); Blow(false); States(); Elements(P3, false);
                    if (Miss) { Shows(); return; }
                    CritRoll(P2); Lands();
                    return;
                case 0x37: if (!Hits(100, On[Evade])) return; SwordBlow(); Blow(); TwoHands(); States(); CritRoll(P1); Lands(); return;
                case 0x38: if (!Hits(P1, On[Evade])) return; KnifeBlow(); Blow(false); States(); Lands(); return;
                case 0x39: if (Void) { Shows(); return; } BellBlow(); ShellAndToad(); Lands(); return;
                case 0x3A: if (!Hits(P1, On[Evade])) return; AxeBlow(); Blow(false); TwoHands(); States(); Lands(); return;
                case 0x3B:
                    Chances(P1, On[MagicEvade]);
                    Aegis(); ShellHit(); Roll();
                    if (Miss) { Shows(); return; }
                    RodBlow(); ShellAndToad(); BlowElement(P3);
                    return;
                case 0x3C: if (!Hits(P1, On[Evade])) return; AxeBlow(); Runes(); Blow(); TwoHands(); States(); Lands(); return;
                case 0x3D:
                    HitSpell();
                    if (!Miss) ToCritical();
                    if (Miss) return;
                    LastsFor(); Puts2(P3);
                    Missed = 0;
                    return;
                case 0x3E: if (dice.Percent() < P1) ToCritical(); else { LastsFor(); Puts4(P3); } return;
                case 0x3F:
                    Aegis();
                    if (Miss) return;
                    RandomSpell(); ShellAndToad(); Lands();
                    if (Damage >= Word(On, Hp)) Puts1(Zombie);
                    return;
                case 0x40:
                    HitSpell();
                    if (Miss) return;
                    if ((P2 & 0x80) != 0) On[Row] ^= 0x80; else if ((P2 & 0x40) != 0) On[Row] &= 0x7F; else By[Row] |= 0x80;
                    return;
                case 0x41: StrengthSpell(); States(); Lands(); return;
                case 0x42: NormalSpell(); Cures(); Clears((P1 & 0x80) != 0 ? Status1 : Status2, P3); return;
                case 0x45: Chances(P1, 0); HitBlow(); if (Miss) return; ThrownBlow(); CommandChanges(); States(); Lands(); return;
                case 0x46: GilBlow(); Lands(); return;
                case 0x47: if ((On[Kind] & 0x04) == 0) { Misses(); return; } LastsFor(); Puts3(P3); return;
                case 0x49:
                    ByLevel();
                    if ((By[ArmorProperties] & 0x04) != 0) HitChance = HitChance << 1 & 0xFF;
                    Roll();
                    if (Miss) return;
                    if (IsHeavy(On)) Misses(); else On[CommandStatus] |= 0x08;
                    return;
                case 0x4A: case 0x4B: AtLevel(); if (Miss) return; if (IsUndead(On)) FillHp(On); else Puts1(P3, true); return;
                case 0x4C: AtLevel(); if (!Miss) { LastsFor(); Puts2(P3, true); } return;
                case 0x4D:
                    AtLevel();
                    if (Miss) return;
                    Gravity();
                    P2 = 60; LastsFor(); Puts2(P3, true);
                    Missed = 0;
                    return;
                case 0x4E: AtLevel(); if (!Miss) { Flare(); SpellLands(P3); } Forgive(); return;
                case 0x4F:
                    if (OnIsHere) { Misses(); return; }
                    Revives();
                    if (!Miss && dice.Percent() < P1) Puts1(Zombie);
                    return;
                case 0x50:
                    HitBodySpell();
                    if (Miss) return;
                    GoblinBlow();
                    if (On[Level] == By[Level]) { attack = W(attack << 3); defense = 0; }
                    ProtectAndSize(); Lands(); Puts1(P3);
                    Missed = 0;
                    return;
                case 0x51:
                    HitSpell();
                    if (Miss) return;
                    if ((P2 & 0x80) != 0) Halve(On, Level);
                    if ((P2 & 0x40) != 0) Halve(On, Level);
                    if ((P2 & 0x20) != 0) { On[Defense] >>= 1; On[MagicDefense] >>= 1; }
                    if ((P2 & 0x10) != 0) Add(On, Level, P3);
                    if ((P2 & 0x08) != 0) On[Level] = (byte)(On[Level] < P3 ? 1 : On[Level] - P3);
                    if ((P2 & 0x04) != 0) { Add(On, Attack1, P3); Add(On, Attack2, P3); }
                    if ((P2 & 0x02) != 0) { Add(On, Defense, P3); Add(On, MagicDefense, P3); }
                    return;
                case 0x52: HitSpell(); if (!Miss) Puts3Alone(P2, P3); if (!Miss) Leaks(0xFF); return;
                case 0x53: HitSpell(); if (!Miss) MpDamage = Sixteenths(Word(On, Mp), P2); return;
                case 0x54: HitSpell(); if (!Miss) Damage = Math.Min(W(Word(By, MaxHp) - Word(By, Hp)), Most); return;
                case 0x55: CuresAll(); FillMp(On); By[Status1] |= (byte)P3; return;
                case 0x56: HitSpell(); if (!Miss) On[Status4] ^= (byte)P3; return;
                case 0x57: LastsFor(); Puts2(P3); Missed = 0; Puts1(P1); Missed = 0; Leaks(0xFF); return;
                case 0x58:
                    HitSpell();
                    if (Miss) return;
                    Flare(); ManyTargets(); ShellAndToad(); Lands();
                    P2 = P3; LastsFor(); Puts2(Paralyze);
                    Missed = 0;
                    Leaks(0xFF);
                    return;
                case 0x59: Drinks(); return;
                case 0x5A: Heal = CurrentHp; return;
                case 0x5C: HitSpell(); if (!Miss) { CuresAll(); Puts1(P3); } return;
                case 0x5D: HitSpell(); if (!Miss) Revives(); if (!Miss) Puts1(Zombie); return;
                case 0x5F: if ((On[Kind] & P1) == 0) { Misses(); return; } Flare(); Lands(); Leaks(P3); return;
                case 0x63: GrandCross(); return;
                case 0x64: if (!Hits(100, On[Evade] >> 1)) return; ChickenBlow(); Blow(); States(); SwordLands(-1); return;
                case 0x6B: On[ElementUp] |= (byte)P3; On[Proof1] |= (byte)P2; On[Kind] |= (byte)P1; return;
                case 0x6C: NormalSpell(); if ((On[Kind] & P3) != 0) attack = W(attack << 3); ShellAndToad(); Lands(); return;
                case 0x6D:
                    HitSpell();
                    if (Miss) return;
                    attack = W(Word(By, MaxHp) - Word(By, Hp)) >> 1; defense = 0; m = 1;
                    Drains();
                    return;
                case 0x6E: if (!Hits(100, On[Evade])) return; BraveBlow(); Blow(); TwoHands(); States(); SwordLands(-1); return;
                case 0x6F: StrongBlow(); ProtectAndSize(); Lands(); return;
                case 0x70: if (OnIsHere) Misses(); else Puts4(P3); return;
                case 0x72: if (!Hits(100, On[Evade] >> 1)) return; KnifeBlow(); Blow(false); States(); CritByKind(); Lands(); return;
                case 0x73: if (!Hits(100, On[Evade])) return; SwordBlow(); CommandChanges(); FromTheAir(); States(); CritByKind(); Lands(); return;
                case 0x74: Misses(); return;
            }
        }

        void Medicine() { if ((By[Passives2] & 0x10) != 0) m = W(m << 1); }
        void Part(int of) { int n = Sixteenths(of, P2); if (healed) Heal = n; else Damage = n; }
        void BlowElement(int of) { Elements(of, false); if (Miss) Shows(); else Lands(); }
    }
}
#endif
