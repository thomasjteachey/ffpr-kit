using System;
using System.Text;

namespace PrKit.Events
{
    // The SNES story state the VM keeps (docs/one-button-porting.md "State"): event bits (NPC switches among them),
    // event words and battle bits. It lives in the mod's save (SnesEventSaves), not in the PR's flags; phase 2 adds
    // the mirror that sets the few PR flags the PR's own systems read.
    public sealed class SnesEventState
    {
        public byte[] Bits;
        public ushort[] Words;
        public readonly byte[] BattleBits = new byte[32];   // 256 battle bits (B7-B9)
        public (int SnesMap, int X, int Y)? Left;           // the world map the party last left, and the spot (WorldReturn)

        public SnesEventState(int bitCount = 0x800, int wordCount = 32)
        {
            Bits = new byte[(Math.Max(bitCount, 8) + 7) / 8];
            Words = new ushort[Math.Max(wordCount, 1)];
        }

        public bool Bit(int b) => b >= 0 && b / 8 < Bits.Length && (Bits[b / 8] & (1 << (b % 8))) != 0;

        // -> true when the bit changed
        public bool SetBit(int b, bool on)
        {
            if (b < 0 || b / 8 >= Bits.Length || Bit(b) == on) return false;
            if (on) Bits[b / 8] |= (byte)(1 << (b % 8));
            else Bits[b / 8] &= (byte)~(1 << (b % 8));
            return true;
        }

        public bool BattleBit(int b) => b >= 0 && b < 256 && (BattleBits[b / 8] & (1 << (b % 8))) != 0;

        public bool SetBattleBit(int b, bool on)
        {
            if (b < 0 || b >= 256 || BattleBit(b) == on) return false;
            if (on) BattleBits[b / 8] |= (byte)(1 << (b % 8));
            else BattleBits[b / 8] &= (byte)~(1 << (b % 8));
            return true;
        }

        // hex of the bit bytes (the SNES's 7E/1E80.. as the test tools read them)
        public string BitsHex()
        {
            var sb = new StringBuilder(Bits.Length * 2);
            foreach (var b in Bits) sb.Append(b.ToString("x2"));
            return sb.ToString();
        }

        public void LoadBitsHex(string hex)
        {
            Array.Clear(Bits, 0, Bits.Length);
            for (int i = 0; i + 1 < hex.Length && i / 2 < Bits.Length; i += 2) Bits[i / 2] = Convert.ToByte(hex.Substring(i, 2), 16);
        }

        // the whole state as one string (bits, words, battle bits, the world spot if any), for the mod's save
        public string Serialize()
        {
            var w = new StringBuilder();
            foreach (var x in Words) w.Append(x.ToString("x4"));
            var bb = new StringBuilder();
            foreach (var x in BattleBits) bb.Append(x.ToString("x2"));
            return $"v1;{BitsHex()};{w};{bb}" + (Left is { } l ? $";{l.SnesMap},{l.X},{l.Y}" : "");
        }

        public bool Deserialize(string s)
        {
            var parts = (s ?? "").Split(';');
            if (parts.Length is not (4 or 5) || parts[0] != "v1") return false;
            LoadBitsHex(parts[1]);
            Array.Clear(Words, 0, Words.Length);
            for (int i = 0; i + 3 < parts[2].Length && i / 4 < Words.Length; i += 4) Words[i / 4] = Convert.ToUInt16(parts[2].Substring(i, 4), 16);
            Array.Clear(BattleBits, 0, BattleBits.Length);
            for (int i = 0; i + 1 < parts[3].Length && i / 2 < BattleBits.Length; i += 2) BattleBits[i / 2] = Convert.ToByte(parts[3].Substring(i, 2), 16);
            var at = parts.Length > 4 ? parts[4].Split(',') : Array.Empty<string>();
            Left = at.Length == 3 && int.TryParse(at[0], out int m) && int.TryParse(at[1], out int x) && int.TryParse(at[2], out int y) ? (m, x, y) : null;
            return true;
        }
    }
}
